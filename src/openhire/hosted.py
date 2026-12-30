"""Hosted mode: the same server, run by the maintainer at a public URL.

Why: ChatGPT (and any client that only takes a URL) cannot start a local process, so for
those users OpenHire has to be reachable somewhere. Everything that reaches this host is
what the tools take by protocol: search filters, a company name or domain, a board URL, an
anonymous client-generated fingerprint. A résumé, name, email or phone never fits through
any tool (tests/test_privacy.py). The local install stays the recommended path: there,
nothing of a search leaves the user's machine, and watches live on their own disk.

What hosted mode adds to `ohp serve --transport streamable-http`:
  - a landing page at `/`, a `/livez` for the platform's health check and a `/healthz`
    for monitors (version, index state);
  - a sentence in the MCP `instructions` saying where a request goes;
  - a per-IP and a global rate limit (a public URL with no auth needs one);
  - stateless streamable HTTP (a restart does not strand sessions);
  - a worker that notices the new weekly snapshot, stages it next to the live index and
    restarts the process to activate it, carrying watches and application records over
    (`pipeline/snapshot.py`; the restart loop is hosted/entrypoint.sh).

Turned on with OPENHIRE_HOSTED=1. Nothing here runs in local mode.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__, house_style

ENV_FLAG = "OPENHIRE_HOSTED"
REPO_URL = "https://github.com/gzchenhao/openhire"
PRIVACY_URL = f"{REPO_URL}/blob/main/docs/PRIVACY.md"
DEFAULT_PUBLIC_URL = "https://openhire-vlny.onrender.com"
MCP_PATH = "/mcp"

# Appended to the server's MCP instructions in hosted mode, so the agent can tell the user
# where this request goes and what the alternative is.
NOTICE = (
    " HOSTED ENDPOINT: this server is run by the maintainer (gzchenhao) at a public URL for "
    "clients that can only reach a URL, such as ChatGPT connectors. What reaches this host is "
    "exactly what the tools take: search filters, a company name or domain, a board URL, the "
    "anonymous fingerprint. No résumé, name, email or phone, ever. The host keeps no log of "
    "queries. Watches and application records are stored in this host's index, keyed by the "
    "fingerprint, and carried over across weekly index refreshes, but EVERY REDEPLOY OF THIS HOST "
    "DELETES THEM, and the host is redeployed with each OpenHire release (often several times a "
    "week). Tell the user so before you register a watch, suggest they keep a copy of the "
    "conditions to register it again, and when a check finds no watch, say it was most likely "
    "reset by an update, not that they never set one. For a watch that lasts, run OpenHire locally "
    "(`uvx openhire serve`). Privacy terms: " + PRIVACY_URL
)


# Put on every watch / application result in hosted mode (Howard, 2026-11-17): Render's free
# plan has no persistent disk, so each redeploy (every release) starts from an empty user state.
STATE_RESET_NOTE = {
    "zh": "托管版提醒：盯岗和投递记录存在这台公共服务器上，OpenHire 每次发版更新服务器都会清空（常常一周几次）。"
          "请把条件记下来，被清空后重新登记一次；想长期保留，就在自己电脑上安装 OpenHire。",
    "en": "Hosted endpoint: watches and application records live on this public server and are deleted "
          "whenever it is updated for an OpenHire release (often several times a week). Keep the conditions "
          "to register again after a reset; for records that last, install OpenHire on your own computer.",
}


def is_hosted() -> bool:
    return os.environ.get(ENV_FLAG, "").strip().lower() not in ("", "0", "false", "no")


def public_url() -> str:
    explicit = os.environ.get("OPENHIRE_HOSTED_PUBLIC_URL")
    if explicit:
        return explicit.rstrip("/")
    render = os.environ.get("RENDER_EXTERNAL_URL")  # set by Render
    if render:
        return render.rstrip("/")
    space_host = os.environ.get("SPACE_HOST")  # set by Hugging Face Spaces
    if space_host:
        return f"https://{space_host}".rstrip("/")
    return DEFAULT_PUBLIC_URL


# --- rate limit ----------------------------------------------------------------------------
class RateLimit:
    """Fixed one-minute windows, per client address and for the host as a whole.

    Pure ASGI so it wraps the SDK's Starlette app without touching it; lifespan and other
    non-HTTP scopes pass straight through. Exempt paths are what monitors poll. The per-IP
    figure is generous on purpose: ChatGPT's connector traffic for many users arrives from a
    few egress addresses, and the limit is there against a runaway client, not against use.
    """

    def __init__(self, app, per_ip: int = 300, total: int = 3000, window: float = 60.0,
                 exempt: tuple[str, ...] = ("/", "/healthz", "/livez"), clock: Callable[[], float] = time.monotonic):
        self.app = app
        self.per_ip = per_ip
        self.total = total
        self.window = window
        self.exempt = set(exempt)
        self.clock = clock
        self.lock = threading.Lock()
        self.window_start = clock()
        self.counts: dict[str, int] = {}
        self.total_count = 0

    @staticmethod
    def client_ip(scope: dict) -> str:
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        forwarded = headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip() or "?"
        client = scope.get("client")
        return client[0] if client else "?"

    def allow(self, ip: str) -> tuple[bool, int]:
        """(allowed, seconds until the window resets)."""
        now = self.clock()
        with self.lock:
            if now - self.window_start >= self.window:
                self.window_start = now
                self.counts = {}
                self.total_count = 0
            self.total_count += 1
            n = self.counts.get(ip, 0) + 1
            self.counts[ip] = n
            retry = int(self.window - (now - self.window_start)) + 1
            if n > self.per_ip or self.total_count > self.total:
                return False, retry
            return True, 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") in self.exempt:
            await self.app(scope, receive, send)
            return
        ok, retry = self.allow(self.client_ip(scope))
        if ok:
            await self.app(scope, receive, send)
            return
        body = json.dumps({
            "error": "rate_limited",
            "message": (f"too many requests from this address; try again in {retry} s, "
                        "or run OpenHire locally (uvx openhire serve)"),
        }).encode("utf-8")
        await send({"type": "http.response.start", "status": 429, "headers": [
            (b"content-type", b"application/json"),
            (b"retry-after", str(retry).encode("ascii")),
            (b"content-length", str(len(body)).encode("ascii")),
        ]})
        await send({"type": "http.response.body", "body": body})


# --- index state ---------------------------------------------------------------------------
def index_stats() -> dict[str, Any]:
    """Counts a monitor and the landing page show. The public numbers people may quote are
    still docs/numbers.json; this is only 'is the index loaded and how old is it'."""
    from sqlalchemy import func, select

    from .db import session_scope
    from .db.models import Company, Job

    try:
        with session_scope() as s:
            companies = s.scalar(select(func.count()).select_from(Company)) or 0
            jobs = s.scalar(select(func.count()).select_from(Job)) or 0
            as_of = s.scalar(select(func.max(Job.verified_at)))
    except Exception as e:  # a half-installed index must not take the health route down
        return {"companies": 0, "jobs": 0, "data_as_of": None, "error": f"{type(e).__name__}: {e}"}
    if isinstance(as_of, dt.datetime):
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=dt.timezone.utc)
        as_of_s: str | None = as_of.isoformat()
        age: int | None = (dt.datetime.now(dt.timezone.utc) - as_of).days
    else:
        as_of_s, age = (str(as_of) if as_of else None), None
    return {"companies": companies, "jobs": jobs, "data_as_of": as_of_s, "data_age_days": age}


def health() -> tuple[int, dict[str, Any]]:
    stats = index_stats()
    ready = stats["jobs"] > 0
    body = {"status": "ok" if ready else "index_empty", "version": __version__,
            "index_ready": ready, **stats, "mcp": f"{public_url()}{MCP_PATH}"}
    return (200 if ready else 503), body


def page_html(name: str) -> str:
    """A static page shipped in the package (src/openhire/pages), the same bytes as docs/."""
    from importlib import resources

    return resources.files("openhire.pages").joinpath(name).read_text(encoding="utf-8")


def checklist_html() -> str:
    return page_html("checklist.html")


def landing_html() -> str:
    stats = index_stats()
    url = public_url()
    as_of_raw = (stats.get("data_as_of") or "")[:10]
    e = html.escape
    endpoint = f"{e(url)}{MCP_PATH}"
    companies, jobs = stats.get("companies", 0), stats.get("jobs", 0)
    claim = "https://github.com/gzchenhao/openhire/issues/new?template=employer_claim.yml"
    date_line = f'<p class="page-date">{e(as_of_raw)}</p>\n' if as_of_raw else ""
    zh = f"""{date_line}<h1>OpenHire · 托管 MCP 端点</h1>
<p class="dim">已读不回？先看岗位还在不在。公司用 AI 筛你，你也用 AI 筛公司。</p>
<p>让 AI 助手直接从雇主自己的系统里替你找工作，简历不经过我们。岗位还在不在，公司真不真，投之前先查一遍。</p>
<p>MCP 地址：<code>{endpoint}</code>（streamable HTTP，不用登录）</p>
<p class="dim">版本 {e(__version__)} · 索引 {companies} 家雇主、{jobs:,} 条岗位 · 数据日期 {e(as_of_raw or "尚未加载")}</p>
<h2>接入</h2>
<p>用<a href="{e(url)}/connect">连接向导</a>。选你用的 AI 助手，只看它的步骤。</p>
<ul>
<li><p class="lead">ChatGPT（付费档）</p><p>打开 设置 → 连接器 → 高级。打开开发者模式。新建连接器：名称填 <code>OpenHire</code>，地址填 <code>{endpoint}</code>，认证选无。开新对话，打开这个连接器，再提问。</p></li>
<li><p class="lead">能填网址的 MCP 客户端</p><p>豆包自定义连接器、Cherry Studio、Cline、Cursor 等：把 <code>{endpoint}</code> 加成 streamable-HTTP 服务器。</p></li>
<li><p class="lead">装在自己电脑上（推荐）</p><p>运行 <code>uvx openhire serve</code>。在 Claude、豆包、DeepSeek（经 Cherry Studio / Chatbox）、Cursor 或腾讯 WorkBuddy 里加一行配置。搜索内容不经过我们。</p></li>
</ul>
<h2>页面</h2>
<ul>
<li><p class="lead"><a href="{e(url)}/connect">连接向导</a></p><p>选你用的 AI 助手（ChatGPT、Claude、豆包、DeepSeek、Cursor、腾讯 WorkBuddy、VS Code）。只看它的步骤。</p></li>
{house_style.COMMANDS_ZH}
<li><p class="lead"><a href="{e(url)}/checklist">求职清单</a></p><p>找工作的七步。每一步写明谁做、去哪里做。免费，不用注册，中英文切换。</p></li>
<li><p class="lead"><a href="{e(url)}/check-company">查公司</a></p><p>入职前核对公司。只有官方网站，免费。</p></li>
<li><p class="lead"><a href="{e(url)}/portals">读不到的招聘门户</a></p><p>岗位放在飞书、BOSS 直聘或没有列表的官网上的公司。点它们自己的招聘页。</p></li>
<li><p><a href="https://gzchenhao.github.io/openhire/employers.html">给雇主</a> · <a href="{e(PRIVACY_URL)}">隐私说明</a> · <a href="{e(REPO_URL)}">源码</a> · <a href="https://cnb.cool/gzchenhao/openhire">国内代码镜像</a></p></li>
</ul>
<h2>这台主机收到什么</h2>
<ul>
<li><p>只收工具参数：搜索条件、公司名或域名、招聘页网址、匿名指纹。不收简历、姓名、邮箱、电话。</p></li>
<li><p>不记查询日志。盯岗和投递记录按指纹存在这台主机上。主机重建后，记录没了。要长期盯岗，在自己电脑上运行 OpenHire。</p></li>
<li><p>每个地址有限流。索引是每周公开的快照。</p></li>
<li><p>完整条款看<a href="{e(PRIVACY_URL)}">隐私说明</a>。源码和数字看 <a href="{e(REPO_URL)}">GitHub</a>。</p></li>
</ul>
<hr>
{house_style.STAR_ZH}
<p class="dim">数据有误或想更正贵公司的岗位状态？<a href="{claim}">雇主认领入口</a>，免费，也可以直接要求我们把贵公司从索引中移除。</p>"""
    en = f"""{date_line}<h1>OpenHire · hosted MCP endpoint</h1>
<p class="dim">Companies screen you with AI. Screen them back. Ghosted? Check whether the job is still open first.</p>
<p>Let an AI assistant find jobs for you in employers' own systems. Your résumé never reaches us. Is the job still open? Is the company real? Check both before you apply.</p>
<p>MCP endpoint: <code>{endpoint}</code> (streamable HTTP, no authentication)</p>
<p class="dim">Version {e(__version__)} · index {companies} employers, {jobs:,} postings · data as of {e(as_of_raw or "not loaded yet")}</p>
<h2>Connect</h2>
<p>Use the <a href="{e(url)}/connect">connect guide</a>. Select your AI assistant and see only its steps.</p>
<ul>
<li><p class="lead">ChatGPT (paid plans)</p><p>Open Settings → Connectors → Advanced. Turn on Developer mode. Create a connector: name <code>OpenHire</code>, URL <code>{endpoint}</code>, authentication none. Start a new chat, turn on the connector, and ask.</p></li>
<li><p class="lead">MCP clients that take a URL</p><p>Doubao custom connector, Cherry Studio, Cline, Cursor and others: add <code>{endpoint}</code> as a streamable-HTTP server.</p></li>
<li><p class="lead">On your own computer (recommended)</p><p>Run <code>uvx openhire serve</code>. Add one line of config in Claude, Doubao, DeepSeek (via Cherry Studio / Chatbox), Cursor or Tencent WorkBuddy. Nothing of a search reaches us.</p></li>
</ul>
<h2>Pages</h2>
<ul>
<li><p class="lead"><a href="{e(url)}/connect">Connect guide</a></p><p>Select your AI assistant (ChatGPT, Claude, Doubao, DeepSeek, Cursor, Tencent WorkBuddy, VS Code). See only its steps.</p></li>
{house_style.COMMANDS_EN}
<li><p class="lead"><a href="{e(url)}/checklist">Job-search checklist</a></p><p>Seven steps. Each step says who does it and where. Free. No sign-up. Chinese and English.</p></li>
<li><p class="lead"><a href="{e(url)}/check-company">Check a company</a> (in Chinese)</p><p>Check a company before you join. Official sites only. Free.</p></li>
<li><p class="lead"><a href="{e(url)}/portals">Hiring portals we cannot read</a></p><p>Companies that post on Feishu, BOSS Zhipin or a site with no list. Click their own careers pages.</p></li>
<li><p><a href="https://gzchenhao.github.io/openhire/employers.html">For employers</a> · <a href="{e(PRIVACY_URL)}">Privacy policy</a> · <a href="{e(REPO_URL)}">Source</a> · <a href="https://cnb.cool/gzchenhao/openhire">cnb.cool mirror</a></p></li>
</ul>
<h2>What this host receives</h2>
<ul>
<li><p>Only the tool arguments: search filters, a company name or domain, a careers page address, an anonymous fingerprint. No résumé, name, email or phone, ever, by protocol.</p></li>
<li><p>No query log. Watches and application records stay on this host under the fingerprint. Every update of this host deletes them, and it is updated with each release, often several times a week. For a watch that lasts, run OpenHire on your own computer.</p></li>
<li><p>Each address has a rate limit. The index is the public weekly snapshot.</p></li>
<li><p>Full terms: <a href="{e(PRIVACY_URL)}">privacy policy</a>. Source and numbers: <a href="{e(REPO_URL)}">GitHub</a>.</p></li>
</ul>
<hr>
{house_style.STAR_EN}
<p class="dim">Something wrong, or want to correct the status of your company's postings? <a href="{claim}">Employer claim</a>, free; you can also ask us to remove your company from the index.</p>"""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>OpenHire</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
{house_style.CSS}
</style>
{house_style.NOSCRIPT}
</head>
<body>
{house_style.nav("index", switch=True)}
<main>
<div class="lang-zh">
{zh}
</div>
<div class="lang-en">
{en}
</div>
</main>
{house_style.lang_script("OpenHire · 托管端点", "OpenHire · hosted endpoint")}
</body></html>
"""


# --- snapshot refresh worker ----------------------------------------------------------------
def marker_path(db_path: str | Path) -> Path:
    p = Path(db_path)
    return p.with_name(p.name + ".snapshot-fingerprint")


def check_once(snapshot_url: str, db_path: str | Path, marker: Path | None = None,
               log: Callable[[str], None] = lambda m: print(m, file=sys.stderr)) -> bool:
    """One refresh check. True when a new snapshot was staged (the caller then restarts)."""
    from .pipeline import snapshot as _snapshot

    marker = marker or marker_path(db_path)
    fp = _snapshot.snapshot_fingerprint(snapshot_url)
    if not fp:
        return False
    seen = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
    if not seen:
        # First look after a start: the index was just bootstrapped from this very asset.
        marker.write_text(fp, encoding="utf-8")
        return False
    if fp == seen:
        return False
    try:
        res = _snapshot.stage_snapshot(snapshot_url, db_path)
    except Exception as e:  # keep serving the old index; try again next round
        log(f"openhire: staging the new snapshot failed ({type(e).__name__}: {e}); will retry")
        return False
    marker.write_text(fp, encoding="utf-8")
    log(f"openhire: new snapshot staged ({res.companies} employers, {res.jobs:,} jobs, "
        f"data as of {res.data_as_of}); restarting to activate it")
    return True


def start_refresh_worker(snapshot_url: str, db_path: str | Path, wait_index: Callable[[], None],
                         hours: float) -> threading.Thread:
    """Every `hours`, ask the snapshot source whether it changed; if so stage it and stop the
    process (SIGTERM to self: uvicorn shuts down cleanly, the restart loop starts us again,
    and `serve()` activates the staged file before anything opens the index)."""

    def loop() -> None:
        wait_index()
        try:
            check_once(snapshot_url, db_path)  # records the fingerprint of what we booted from
        except Exception as e:
            print(f"openhire: refresh worker: {type(e).__name__}: {e}", file=sys.stderr)
        while True:
            time.sleep(max(hours, 0.05) * 3600)
            try:
                if check_once(snapshot_url, db_path):
                    os.kill(os.getpid(), signal.SIGTERM)
                    return
            except Exception as e:
                print(f"openhire: refresh worker: {type(e).__name__}: {e}", file=sys.stderr)

    t = threading.Thread(target=loop, name="openhire-hosted-refresh", daemon=True)
    t.start()
    return t


# --- app assembly --------------------------------------------------------------------------
_ROUTES_REGISTERED = False
_APP = None


def build_app(mcp, per_ip: int | None = None, total: int | None = None):
    """The ASGI app for hosted mode: the SDK's streamable-HTTP app plus `/`, `/healthz` and
    the rate limit. Built once per process (the SDK's session manager runs once)."""
    global _ROUTES_REGISTERED, _APP
    if _APP is not None:
        return _APP
    import anyio
    from starlette.middleware.cors import CORSMiddleware
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse

    if not _ROUTES_REGISTERED:
        # The two routes that read the index do it on a worker thread, like every tool
        # (mcp_server._off_the_loop): until 0.9.8 each request for /healthz or for the landing
        # page counted the postings on the event loop, and with no index on the table that
        # count read the whole file (379 MB on 2026-12-08) while the server answered nothing
        # else, the host's own health check included.
        @mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)
        async def _healthz(_: Request):
            code, body = await anyio.to_thread.run_sync(health)
            return JSONResponse(body, status_code=code)

        @mcp.custom_route("/livez", methods=["GET"], include_in_schema=False)
        async def _livez(_: Request):
            # 200 as soon as the process answers, before the snapshot is loaded: what a
            # platform's own health check (Render, a load balancer) should poll. /healthz
            # is the stricter "ready with data" answer for monitors.
            return JSONResponse({"status": "alive", "version": __version__})

        @mcp.custom_route("/", methods=["GET"], include_in_schema=False)
        async def _landing(_: Request):
            return HTMLResponse(await anyio.to_thread.run_sync(landing_html))

        # The job-search checklist, served here too because github.io is often unreachable
        # from mainland China (the maintainer, 2026-10-21). Same file as docs/checklist.html.
        @mcp.custom_route("/checklist", methods=["GET"], include_in_schema=False)
        @mcp.custom_route("/checklist.html", methods=["GET"], include_in_schema=False)
        async def _checklist(_: Request):
            return HTMLResponse(checklist_html())

        # 查公司: the official places to verify a company and the anti-scam steps, and nothing
        # else. A third-party site (EarlyTip, a personal-ICP-filed news site) links here, on
        # the condition that this page never carries job listings, an install guide, the
        # product's name or any 求职 / 招聘 / 岗位 wording (reports/088); tests/test_hosted.py
        # pins that. `?from=<site>` is accepted and ignored: this host keeps no log.
        @mcp.custom_route("/check-company", methods=["GET"], include_in_schema=False)
        @mcp.custom_route("/check-company.html", methods=["GET"], include_in_schema=False)
        async def _check_company(_: Request):
            return HTMLResponse(page_html("check-company.html"))

        # The connect guide (0.8.30, reports/100): pick your assistant, get only its steps and
        # the one block to paste. The answer to "the first connection is the hard part", with no
        # postings on it. Same file as docs/connect.html.
        @mcp.custom_route("/connect", methods=["GET"], include_in_schema=False)
        @mcp.custom_route("/connect.html", methods=["GET"], include_in_schema=False)
        async def _connect(_: Request):
            return HTMLResponse(page_html("connect.html"))

        # The same page as a feed EarlyTip renders as its own 查公司 column (reports/095),
        # built from the packaged page, byte for byte docs/check-company.json.
        @mcp.custom_route("/check-company.json", methods=["GET"], include_in_schema=False)
        async def _check_company_feed(_: Request):
            from starlette.responses import Response

            from .check_company_feed import build, dumps

            return Response(dumps(build(page_html("check-company.html"))),
                            media_type="application/json; charset=utf-8")

        # The portal directory, rendered from the registry (the same page as docs/portals.html).
        @mcp.custom_route("/portals", methods=["GET"], include_in_schema=False)
        @mcp.custom_route("/portals.html", methods=["GET"], include_in_schema=False)
        async def _portals(_: Request):
            from .portals_page import render

            return HTMLResponse(render())

        @mcp.custom_route("/c/copy", methods=["POST"], include_in_schema=False)
        async def _copy(request: Request):
            from starlette.responses import Response

            count_copy(request.query_params.get("k"))
            return Response(status_code=204)

        @mcp.custom_route("/c/counts", methods=["GET"], include_in_schema=False)
        async def _copy_counts(_: Request):
            return JSONResponse(copy_counts())

        _ROUTES_REGISTERED = True

    if not (mcp._mcp_server.instructions or "").endswith(NOTICE):
        mcp._mcp_server.instructions = (mcp._mcp_server.instructions or "") + NOTICE
    mcp.settings.stateless_http = True
    inner = mcp.streamable_http_app()
    _APP = CORSMiddleware(
        RateLimit(
            inner,
            per_ip=per_ip or int(os.environ.get("OPENHIRE_HOSTED_RATE_PER_IP", "300")),
            total=total or int(os.environ.get("OPENHIRE_HOSTED_RATE_TOTAL", "3000")),
        ),
        allow_origins=["*"],
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Mcp-Session-Id"],
    )
    return _APP


def serve(mcp, host: str, port: int, snapshot_url: str, db_path: str,
          wait_index: Callable[[], None]) -> None:
    """Run hosted mode: build the app, start the refresh worker, serve with uvicorn."""
    import logging

    import uvicorn

    # Stateless HTTP makes the SDK log "Terminating session" on every request; keep its
    # INFO chatter out of the host's logs (warnings and errors still show).
    logging.getLogger("mcp").setLevel(logging.WARNING)
    app = build_app(mcp)
    hours = float(os.environ.get("OPENHIRE_HOSTED_REFRESH_HOURS", "6"))
    start_refresh_worker(snapshot_url, db_path, wait_index, hours)
    print(f"openhire {__version__}: hosted mode on {host}:{port}{MCP_PATH} (public {public_url()}{MCP_PATH}); "
          f"snapshot checked every {hours:g} h", file=sys.stderr)
    # access_log off: request lines carry client addresses, and the host keeps no log of use.
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False,
                proxy_headers=True, forwarded_allow_ips="*")


# --- anonymous copy counter (2026-11-12, leader approved; docs/PRIVACY.md section 3) -------
# The connect guide's copy button sends one beacon per successful copy: which assistant's
# block, nothing else. Stored as {day: {client: n}}; no address, cookie, user agent or time
# finer than the day. It is how we can tell whether a Zhihu answer led anyone to connect.
COPY_CLIENTS = frozenset({"chatgpt", "claude-desktop", "agent", "doubao", "deepseek", "vscode", "other"})
_COPY_LOCK = threading.Lock()


def _copy_counts_path() -> Path:
    from . import config
    return Path(config.CLIENT_HOME) / "copy_counts.json"


def count_copy(client: str | None, today: dt.date | None = None) -> bool:
    """Add one to today's count for this assistant. Unknown names are dropped, not stored."""
    if client not in COPY_CLIENTS:
        return False
    day = (today or dt.datetime.now(dt.timezone.utc).date()).isoformat()
    path = _copy_counts_path()
    with _COPY_LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault(day, {})
        data[day][client] = data[day].get(client, 0) + 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    return True


def copy_counts() -> dict:
    try:
        return json.loads(_copy_counts_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
