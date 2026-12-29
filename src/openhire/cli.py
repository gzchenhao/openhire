"""`ohp` — the OpenHire command-line interface.

v0.1 「哨兵」. Data pipeline (`seed`, `ingest`, `extract-*`), MCP server (`serve`), and
the agent-facing journey (`init`, `search`, `watch`, `check`, `apply`, `status`).
Output follows the 哨兵 symbol system — see console.py.
"""

from __future__ import annotations

import datetime as dt
import re
import webbrowser

import typer
from sqlalchemy import func, select

from . import __version__, client, console, service
from .console import console as c
from .db import Company, Job, Watch, init_db, session_scope
from .errors import OpenHireError

# Help panels, in the order a reader should meet them. Rich orders panels by the order the
# commands are REGISTERED, which is source order, and source order is historical: `seed`
# and `ingest` were written first, so a job seeker opening `ohp --help` met the index
# maintenance commands before `search`. This group sorts registration into panel order
# instead, so the flat 26-command wall becomes three lists with the user's one on top.
FIND_PANEL = "求职者：从这里开始"
INDEX_PANEL = "索引维护（维护者）"
LAB_PANEL = "抽取实验（维护者）"
_PANEL_ORDER = [FIND_PANEL, INDEX_PANEL, LAB_PANEL]


class _PanelOrderedGroup(typer.core.TyperGroup):
    def list_commands(self, ctx):  # noqa: D102 - click hook
        def key(name: str) -> tuple[int, int]:
            panel = getattr(self.commands[name], "rich_help_panel", None)
            rank = _PANEL_ORDER.index(panel) if panel in _PANEL_ORDER else len(_PANEL_ORDER)
            return (rank, list(self.commands).index(name))

        return sorted(self.commands, key=key)


app = typer.Typer(
    cls=_PanelOrderedGroup,
    add_completion=False,
    no_args_is_help=True,
    help="OpenHire 「哨兵」— agent-native job protocol. Your résumé never passes through our servers, and we never store it.",
)


def _version_callback(value: bool) -> None:
    if value:
        c.print(f"openhire {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        None, "--version", "-V", callback=_version_callback, is_eager=True,
        help="Print version and exit.",
    ),
) -> None:
    """`--version` is what everyone reaches for first; the `version` subcommand stays."""


def _banner() -> None:
    c.print(f"[accent]OPENHIRE[/] [risk]v{__version__} 哨兵 SENTINEL[/]  [muted]· 仅公开 ATS · 简历不经过我们服务器[/]")


# --- seed ---------------------------------------------------------------------
@app.command(rich_help_panel=INDEX_PANEL)
def seed(
    revalidate: bool = typer.Option(False, "--revalidate", help="Read every board on the roster again, not only the new and the moved ones."),
) -> None:
    """Bring the companies table in line with the seed roster.

    An employer new to this index, or one whose row now points at another board, is read once
    before it is registered (HTTP 200 and a jobs array). An employer already here on the same
    board is not read: the crawl that follows reads it, and one read a week is what a board
    is owed. `--revalidate` reads them all, as every run did until 0.9.10.
    """
    from .pipeline import seed_companies

    init_db()
    _banner()
    console.cmd("ohp seed" + (" --revalidate" if revalidate else ""))
    console.out("验证新加入或换了招聘板的种子公司（要求 HTTP 200 + jobs 数组）；名单里原有的不重复读取…"
                if not revalidate else "验证全部种子公司 tenant（要求 HTTP 200 + jobs 数组）…")

    done = {"n": 0}

    def on_result(company, result):
        done["n"] += 1
        mark = "ok" if (result.ok and result.count > 0) else "err"
        glyph = "✓" if mark == "ok" else "×"
        c.print(
            f"  [{'ok' if mark=='ok' else 'errmsg'}]{glyph}[/] "
            f"[muted]{company.ats_vendor:10}[/] {company.name:26} "
            f"[out]jobs={result.count}[/]"
        )

    stats = seed_companies(on_result=on_result, revalidate=revalidate)

    # A title-matched correction goes quiet the moment the employer renames the role, and it
    # goes quiet silently. Surface it here, where CI runs weekly, rather than letting an
    # employer keep believing we are still saying what they asked us to say.
    from .pipeline.seed_runner import stale_claim_titles

    with session_scope() as _s:
        stale = stale_claim_titles(_s)
    if stale:
        console.error(
            "WARN_CLAIM_TITLE_STALE",
            "以下雇主认领里声明的岗位标题已经匹配不到任何在架岗位，声明当前是哑的："
        )
        for cid, titles in stale.items():
            console.out(f"  {cid}: {', '.join(titles)}")
        console.note("请与雇主确认岗位是否改名或已下架，然后更新 seed/claims.py。")

    console.ok(
        f"已验证 {stats.verified} 家公司 · 共 {stats.total_jobs} 条在架 · "
        f"新增 {stats.inserted} · 拒绝 {stats.rejected}"
        + (f" · 原有且招聘板没变、未重复读取 {stats.not_read} 家" if stats.not_read else "")
    )
    gone = stats.retirement or {}
    if gone.get("retired"):
        console.out(f"已不在种子表、不再读取（记录保留）：{', '.join(gone['retired'])}")
    if gone.get("closed"):
        console.out(f"招聘板已不存在，在架岗位标为下架：{', '.join(gone['closed'])}")
    if gone.get("removed"):
        console.out(f"已不在种子表且从未存过岗位，公司行删除：{', '.join(gone['removed'])}")
    if gone.get("returned"):
        console.out(f"回到种子表，恢复读取：{', '.join(gone['returned'])}")
    console.note("入库的只是公司与其公开 ATS 端点——没有任何候选人数据")


# --- ingest -------------------------------------------------------------------
@app.command(rich_help_panel=INDEX_PANEL)
def ingest(
    all_companies: bool = typer.Option(
        False, "--all", "-a", help="Crawl every company now, ignoring freshness tiers."
    ),
    company: list[str] = typer.Option(
        None, "--company", "-c", help="Crawl only these company ids (repeatable)."
    ),
    with_seed: bool = typer.Option(
        False, "--seed", help="Run `seed` first, then ingest."
    ),
    daemon: bool = typer.Option(
        False, "--daemon", help="Run the freshness loop forever (APScheduler)."
    ),
    fail_over: int = typer.Option(
        None, "--fail-over",
        help="Exit non-zero if more than N companies fail to crawl (for unattended runs).",
    ),
) -> None:
    """Fetch due companies from their public ATS and update the local index.

    `--fail-over N` is for scheduled runs with no human watching: a crawl where half the
    boards 404 must not look like a success, or a stale index gets published silently.
    Failures never delete anything — a company that cannot be reached keeps its jobs.
    """
    from .pipeline import run_ingest

    init_db()
    _banner()

    if with_seed:
        seed()

    if daemon:
        _run_daemon()
        return

    console.cmd("ohp ingest" + (" --all" if all_companies else ""))
    company_ids = list(company) if company else None
    respect = not all_companies and not company_ids

    def on_progress(phase, company_ref, result):
        if phase == "fetch" and company_ref is not None:
            mark = "ok" if result.ok else "errmsg"
            glyph = "✓" if result.ok else "×"
            part = "" if getattr(result, "complete", True) else "（没读完）"
            c.print(
                f"  [{mark}]{glyph}[/] [muted]{company_ref.name}[/] "
                f"[out]{'jobs='+str(result.count)+part if result.ok else result.error}[/]"
            )

    stats = run_ingest(company_ids=company_ids, respect_interval=respect, on_progress=on_progress)
    _print_ingest_stats(stats)

    if fail_over is not None and stats.companies_failed > fail_over:
        console.error(
            "ERR_INGEST_TOO_MANY_FAILURES",
            f"{stats.companies_failed} 家抓取失败，超过阈值 {fail_over}——"
            "已存数据未被删除，但索引不完整，请勿发布。",
        )
        raise typer.Exit(1)


def _print_ingest_stats(stats) -> None:
    if stats.companies_crawled == 0 and stats.companies_failed == 0:
        console.out("没有到期需要抓取的公司（freshness 未到）。用 --all 强制全量。")
        return
    console.ok(
        f"抓取 {stats.companies_crawled} 家 · 新 {stats.jobs_new} · 更新 {stats.jobs_updated} · "
        f"未变 {stats.jobs_unchanged} · 下架 {stats.jobs_delisted} · 重挂 {stats.jobs_relisted}"
    )
    console.out(f"LLM/启发式抽取调用：{stats.extractions}（仅 content_hash 变化时）")
    if stats.companies_partial:
        console.out(
            f"{stats.companies_partial} 家只读到一部分，读到的照常入库，没读到的不标下架："
            f"{', '.join(stats.partial_tenants[:12])}"
        )
    if stats.companies_failed:
        console.out(f"{stats.companies_failed} 家抓取失败：{', '.join(stats.failed_tenants[:20])}")


def _run_daemon() -> None:
    from apscheduler.schedulers.blocking import BlockingScheduler

    from . import config
    from .pipeline import run_ingest

    console.ok(
        f"freshness 循环启动 · hot={config.FRESHNESS_HOT_INTERVAL_HOURS}h "
        f"cold={config.FRESHNESS_COLD_INTERVAL_HOURS}h · 每 tenant ≥ "
        f"{config.MIN_TENANT_INTERVAL_MINUTES}min · 并发 ≤ {config.MAX_GLOBAL_CONCURRENCY}"
    )
    console.note("Ctrl-C 退出。只发出对公开 ATS 的 GET 请求，绝不上传任何数据。")

    def tick():
        ts = dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S")
        stats = run_ingest(respect_interval=True)
        if stats.jobs_seen or stats.companies_crawled:
            console.out(
                f"[{ts}] 抓取 {stats.companies_crawled} 家 · 新 {stats.jobs_new} · "
                f"下架 {stats.jobs_delisted}"
            )

    scheduler = BlockingScheduler(timezone="UTC")
    # Check for due companies every 10 minutes; per-tenant floor still applies.
    scheduler.add_job(tick, "interval", minutes=10, next_run_time=dt.datetime.now())
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        console.out("freshness 循环已停止。")


# --- serve --------------------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def serve(
    transport: str = typer.Option(
        "stdio", "--transport", "-t",
        help='"stdio" (Claude Desktop / Cursor / Windsurf) | "sse" | "streamable-http" (hosted).',
    ),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address for sse / streamable-http."),
    port: int = typer.Option(8000, "--port", help="Port for sse / streamable-http."),
) -> None:
    """Start the MCP server. First run auto-downloads the public snapshot if the index is empty."""
    from .mcp_server import serve as _serve

    if transport not in ("stdio", "sse", "streamable-http"):
        console.error("ERR_BAD_TRANSPORT", 'transport must be "stdio", "sse" or "streamable-http".')
        raise typer.Exit(2)
    # NOTE: no banner/stdout chatter — stdio transport owns stdout for the MCP protocol.
    _serve(transport=transport, host=host, port=port)


# --- search -------------------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def search(
    skills: str = typer.Option(None, "--skills", help="Comma-separated skills (ANY overlap), or 'auto'."),
    required_skills: str = typer.Option(None, "--required-skills", help="Comma-separated skills that must ALL be present (AND)."),
    remote: bool = typer.Option(False, "--remote", help="Only fully-remote roles."),
    remote_scope: str = typer.Option(None, "--remote-scope", help="worldwide | region_locked | country_locked | unknown."),
    min_salary: str = typer.Option(None, "--min-salary", help="Salary floor, e.g. 600000 / 60w / 600k."),
    currency: str = typer.Option(None, "--currency", help="Restrict to a stated-pay currency, e.g. USD."),
    require_stated_salary: bool = typer.Option(False, "--require-stated-salary", help="Drop roles with no published pay."),
    role_family: str = typer.Option(None, "--role-family", help="Only this family, e.g. engineering (keeps sales/SA out)."),
    offset: int = typer.Option(0, "--offset", help="Skip this many ranked results (paging)."),
    company: str = typer.Option(None, "--company", help="One employer: id or any part of the name, e.g. unitree / 宇树 / XPeng."),
    distinct: bool = typer.Option(False, "--distinct", help="One row per role instead of one per city."),
    location: str = typer.Option(None, "--location", help="Substring of the location text, e.g. 北京 / Beijing / Remote."),
    title: str = typer.Option(None, "--title", help="Comma-separated title words, ANY match, e.g. 招聘 / recruit,hrbp / 感知. The filter for roles no skill tag names."),
    title_exclude: str = typer.Option(None, "--title-exclude", help="Comma-separated title words to keep OUT, e.g. 专家 / manager."),
    seniority: str = typer.Option(None, "--seniority", help="Comma-separated levels the title names: ic / management, or intern, junior, senior, staff, lead, manager, director, unknown."),
    sector: str = typer.Option(None, "--sector", help="autonomous_driving / embodied_ai / ai_infra / semiconductors / battery / aerospace / finance / other (or 智驾 / 具身 / 大模型 / 芯片 / 电池 / 航天 / 金融 / 其他)."),
    entry_level: bool = typer.Option(False, "--entry-level", help="Only postings open to a new graduate (校招 / 实习 / 无经验要求 / junior)."),
    posted_within_days: int = typer.Option(None, "--posted-within-days", help="Only postings the employer published in the last N days, e.g. 14."),
    limit: int = typer.Option(10, "--limit", help="Max results."),
) -> None:
    """Search the local index (same hard filter + ranking as the MCP tool)."""
    init_db()
    _banner()
    skill_list = _parse_skills(skills)
    req_list = [s.strip().lower() for s in required_skills.split(",")] if required_skills else None
    title_list = [t.strip() for t in title.split(",") if t.strip()] if title else None
    exclude_list = [t.strip() for t in title_exclude.split(",") if t.strip()] if title_exclude else None
    seniority_list = [t.strip() for t in seniority.split(",") if t.strip()] if seniority else None
    floor = _parse_salary_arg(min_salary)
    console.cmd(
        "ohp search"
        + (f" --skills {skills}" if skills else "")
        + (f" --required-skills {required_skills}" if required_skills else "")
        + (" --remote" if remote else "")
        + (f" --remote-scope {remote_scope}" if remote_scope else "")
        + (f" --min-salary {min_salary}" if min_salary else "")
        + (f" --currency {currency}" if currency else "")
        + (" --require-stated-salary" if require_stated_salary else "")
        + (f" --role-family {role_family}" if role_family else "")
        + (f" --limit {limit}" if limit != 10 else "")
        + (f" --offset {offset}" if offset else "")
        + (f" --company {company}" if company else "")
        + (" --distinct" if distinct else "")
        + (f" --location {location}" if location else "")
        + (f" --title {title}" if title else "")
        + (f" --title-exclude {title_exclude}" if title_exclude else "")
        + (f" --seniority {seniority}" if seniority else "")
        + (f" --sector {sector}" if sector else "")
        + (" --entry-level" if entry_level else "")
        + (f" --posted-within-days {posted_within_days}" if posted_within_days else "")
    )
    try:
        with session_scope() as s:
            results = service.search_jobs(
                s, skill_list, remote or None, floor, limit,
                required_skills=req_list, currency=currency,
                require_stated_salary=require_stated_salary, remote_scope=remote_scope,
                role_family=role_family, offset=offset, company=company,
                collapse_role_group=distinct, location=location, title=title_list,
                seniority=seniority_list, sector=sector, entry_level=entry_level,
                posted_within_days=posted_within_days, title_exclude=exclude_list,
            )
    except OpenHireError as e:
        # `--role-family recruiting` used to return Waymo engineers: the unknown value was
        # ignored and the whole index came back, which read as "no HR jobs here".
        console.error(e.code, e.message)
        raise typer.Exit(2)
    if not results:
        # Only the MCP boundary used to explain an empty list; the CLI just said "no
        # matches", which is the same sentence for "you spelled it wrong", "nobody is
        # hiring for this" and "you have no index at all". A first-time CLI user got the
        # third one and had no way to tell.
        with session_scope() as s:
            why = service.diagnose_empty_search(
                s, skills=skill_list, required_skills=req_list,
                role_family=role_family, currency=currency, company=company,
                title=title_list, location=location, seniority=seniority_list, sector=sector,
                entry_level=entry_level, posted_within_days=posted_within_days,
                remote=remote or None, min_salary=floor, require_stated_salary=require_stated_salary,
                remote_scope=remote_scope, title_exclude=exclude_list,
            )
        console.out("无匹配结果。")
        known_rows = why.get("known_not_indexed") or []
        if why.get("hint") and not known_rows:
            console.note(why["hint"])
        for known in known_rows:
            # Known and deliberately absent: give the portal, so the seeker is not left
            # with "not indexed" and nowhere to go. The English `hint` is written for an
            # agent relaying the answer; a person at this terminal gets only this note.
            reason_zh = known.get("reason_zh") or "我们视为访问控制、不绕过"
            if not known.get("employer_opt_in"):
                # A former employer: there is no portal to send anyone to.
                console.note(f"{known['name']} 未收录（{reason_zh}）。")
                continue
            portal = known.get("careers_url") or "（招聘站地址未确认）"
            console.note(f"{known['name']} 未收录（{reason_zh}）。请直接去雇主自己的招聘站：{portal}")
        for tag, close in (why.get("suggestions") or {}).items():
            if close:
                console.note(f"{tag} → 是不是想找：{', '.join(close)}")
        raise typer.Exit(code=0 if not why.get("index_empty") else 1)
    console.ok(f"{len(results)} 条结果 · 服务端只做硬过滤 + 固定排序，精排交给客户端 Agent")
    if company and len(results) >= limit <= service.MAX_PAGE_SIZE:
        # An agent paged one employer at the default 10, saw no HR row in the ten, and
        # reported the employer had none; the HRBP was row 30-something.
        console.note(
            f"只显示了前 {limit} 条，该雇主可能还有更多：加 --limit / --offset 翻页，"
            "或用 --title 直接指名（如 --title 招聘）。"
        )
    if limit > service.MAX_PAGE_SIZE:
        # Silently handing back one page when 200 were asked for is how a reviewer
        # concluded the index only held 100 XPeng jobs.
        console.note(
            f"你要了 {limit} 条，但一次最多返回 {service.MAX_PAGE_SIZE} 条。这是第 1 页，"
            f"继续翻：ohp search ... --offset {offset + service.MAX_PAGE_SIZE}"
        )
    for r in results:
        _print_job(r)
    _maybe_star_hint()


REPO_URL = "https://github.com/gzchenhao/openhire"


def _maybe_star_hint() -> None:
    """One-time, value-triggered star hint (see client.star_hint_due for the rules)."""
    if not client.star_hint_due():
        return
    console.rule()
    console.console.print(
        # Outward-copy rule 2: the narrative is "deep-tech recruiter", and "a PM who does
        # not write code" is the second business card that rule exists to stop. This line
        # ships to every CLI user, so it was the most-read place we were breaking our own
        # rule. What matters to a reader here is the data, not who maintains it.
        "[ok]★[/] OpenHire 的岗位数据每周自动刷新，全部来自雇主官网的公开接口。"
        "觉得有用？给个 star："
    )
    console.console.print(
        f"  [link={REPO_URL}]{REPO_URL}[/link]  [muted](或敲 `ohp star` 直接打开；本提示只出现这一次)[/]"
    )
    console.rule()
    client.mark_star_hint_shown()


@app.command(rich_help_panel=FIND_PANEL)
def star(
    no_open: bool = typer.Option(False, "--no-open", help="Print the URL only; don't open a browser."),
) -> None:
    """Open the OpenHire GitHub repo — the one place a star actually helps."""
    console.cmd("ohp star")
    console.out(REPO_URL)
    if no_open:
        return
    try:
        opened = bool(webbrowser.open(REPO_URL))
    except Exception:
        opened = False
    console.ok("已在浏览器打开" if opened else "无法自动打开，请手动访问上面的链接")


def _parse_skills(skills: str | None) -> list[str] | None:
    if not skills:
        return None
    if skills.strip().lower() == "auto":
        # 'auto' → use the locally-derived skills from `ohp init --scan`.
        fp = client.load_fingerprint()
        return list(fp.skills) if fp and fp.skills else None
    return [s.strip().lower() for s in skills.split(",") if s.strip()]


def _parse_salary_arg(value: str | None) -> int | None:
    """Parse salary like '600000', '60w'/'60万' (万), '600k'."""
    if value is None:
        return None
    s = str(value).strip().lower().replace(",", "").replace("，", "")
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(w|万|k|m)?$", s)
    if not m:
        raise typer.BadParameter(f"无法解析薪资：{value!r}（示例：600000 / 60w / 600k）")
    num = float(m.group(1))
    mult = {"w": 10000, "万": 10000, "k": 1000, "m": 1_000_000, None: 1}[m.group(2)]
    return int(num * mult)


def _salary_period_suffix(period: str | None) -> str:
    """Monthly pay must say so — otherwise 25000 CNY/月 reads as an annual figure."""
    return "/月" if period == "monthly" else ""


def _print_job(r: dict) -> None:
    # One side of the range can now be absent on purpose: an ATS that reports 0 as "not
    # specified" has its floor blanked (see service.usable_salary). Interpolating that
    # straight into the string printed "USD None–50003", which reads like a bug in the
    # employer's data rather than a number we chose not to stand behind.
    lo, hi = r.get("salary_min"), r.get("salary_max")
    sal = ""
    if lo or hi:
        cur = r.get("salary_currency") or ""
        per = _salary_period_suffix(r.get("salary_period"))
        if lo and hi:
            span = f"{lo:,}–{hi:,}"
        elif hi:
            span = f"最高 {hi:,}"      # floor not stated by the ATS
        else:
            span = f"{lo:,} 起"        # ceiling not stated
        sal = f" · {cur} {span}{per}".replace("  ", " ")
    scope = r.get("remote_scope")
    regions = r.get("eligible_regions") or []
    scope_str = ""
    if scope:
        scope_str = f" · {scope}" + (f" [{', '.join(regions)}]" if regions else "")
    c.print(
        f"  [accent]⬥[/] [text]{r['company']}[/] · {r['title']} "
        f"[out]({r.get('remote_policy')}{scope_str}{sal})[/]"
    )
    # Say WHY this row matched. A reviewer searched `rust`, saw ten "Security Engineer"
    # titles and filed a filter bug; the filter was correct and the titles just could not
    # show it. `match=1.0` alone asks the reader to trust a number over their own eyes.
    hit = r.get("matched_skills") or []
    hit_str = f" · 命中 {', '.join(hit)}" if hit else ""
    c.print(
        f"     [muted]id={r['job_id']} · datePosted={r.get('datePosted')} · "
        f"days_open={r.get('days_open')} · ghost_score={r['ghost_score']} · "
        f"match={r.get('match_quality', '-')}{hit_str}[/]"
    )
    c.print(f"     [out]▸ {r['apply_channel']}[/]")
    c.print(f"     [muted]# 投递：ohp apply {r['job_id']}[/]")


# --- init (fingerprint) -------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def init(
    scan: str = typer.Option(None, "--scan", help="Local repo directory to derive skills from."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Generate a local skill fingerprint from your own repos. Code never leaves the machine."""
    from pathlib import Path

    _banner()
    if not scan:
        console.error("ERR_SCAN_DIR_REQUIRED", "请用 --scan <目录> 指定要扫描的个人项目目录。")
        raise typer.Exit(1)
    path = Path(scan).expanduser()
    if not path.exists() or not path.is_dir():
        console.error("ERR_DIR_NOT_FOUND", f"目录不存在：{scan}")
        raise typer.Exit(1)

    console.cmd(f"ohp init --scan {scan}")
    # Design STEP 2 — explicit consent before scanning; data never leaves the machine.
    if not console.confirm(
        "扫描仅限个人项目、数据不出本机 · 只提取技能标签、代码永不上传 → 确认",
        assume_yes=yes,
    ):
        console.out("已取消。")
        raise typer.Exit(0)

    console.out(f"分析 {path} …（本地进行）")
    skills, lang_pct, repos = client.scan_repos(path)
    fp = client.load_fingerprint() or client.Fingerprint(
        id=client.new_fingerprint_id(),
        created_at=dt.datetime.now(dt.timezone.utc).isoformat(),
    )
    fp.skills, fp.language_pct, fp.repos_scanned = skills, lang_pct, repos
    if not fp.created_at:
        fp.created_at = dt.datetime.now(dt.timezone.utc).isoformat()
    client.save_fingerprint(fp)

    langs = " · ".join(f"{l.title()} {p}%" for l, p in list(lang_pct.items())[:4])
    extra = " · ".join(s for s in skills if s not in lang_pct)
    console.ok(f"技能指纹已生成（本地）：{langs}" + (f" · {extra}" if extra else ""))
    console.note("无姓名 · 无邮箱 · 无雇主代码 —— 简历？从头到尾没写过")
    console.out(f"指纹 {fp.id} · 扫描 {repos} 个仓库 · 写入 {client.fingerprint_path()}")


# --- watch (register standing intent) ----------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def watch(
    skills: str = typer.Option("auto", "--skills", help="Comma-separated (ANY overlap), or 'auto' (fingerprint)."),
    required_skills: str = typer.Option(None, "--required-skills", help="Comma-separated skills that must ALL be present (AND)."),
    remote: bool = typer.Option(False, "--remote", help="Only fully-remote roles."),
    role_family: str = typer.Option(None, "--role-family", help="Only this family, e.g. engineering (keeps sales/SA out)."),
    min_salary: str = typer.Option(None, "--min-salary", help="e.g. 600000 / 60w / 600k."),
    seniority: str = typer.Option(None, "--seniority", help="Comma-separated levels: ic / management, or intern, junior, senior, staff, lead, manager, director, unknown."),
    title_exclude: str = typer.Option(None, "--title-exclude", help="Comma-separated title words to keep OUT on every pull, e.g. 专家 / manager."),
    daemon: bool = typer.Option(False, "--daemon", help="Poll every 30 min and notify."),
) -> None:
    """Register a standing intent — jobs come knocking, even with the terminal closed."""
    init_db()
    _banner()
    fp = client.load_or_create_fingerprint()

    if daemon:
        _watch_daemon(fp)
        return

    console.cmd("ohp watch --skills " + skills
                + (f" --required-skills {required_skills}" if required_skills else "")
                + (" --remote" if remote else "")
                + (f" --role-family {role_family}" if role_family else "")
                + (f" --min-salary {min_salary}" if min_salary else ""))
    skill_list = _parse_skills(skills)
    filters: dict = {}
    if skill_list:
        filters["skills"] = skill_list
    if required_skills:
        filters["required_skills"] = [s.strip().lower() for s in required_skills.split(",") if s.strip()]
    if remote:
        filters["remote"] = True
    if role_family:
        filters["role_family"] = role_family
    sal = _parse_salary_arg(min_salary)
    if sal is not None:
        filters["min_salary"] = sal
    if seniority:
        filters["seniority"] = [t.strip() for t in seniority.split(",") if t.strip()]
    if title_exclude:
        filters["title_exclude"] = [t.strip() for t in title_exclude.split(",") if t.strip()]

    with session_scope() as s:
        try:
            out = service.watch_intent(s, fp.id, filters)
        except OpenHireError as e:
            console.error(e.code, e.message)
            raise typer.Exit(1)

    console.ok(f"常驻意向已注册 · {out['watch_id']} · 指纹 {fp.id} · 出户内容仅一枚匿名指纹")
    console.out("过滤：" + (", ".join(f"{k}={v}" for k, v in filters.items()) or "（全部）"))
    console.note(out["what_happens_next"]["zh"] + "（终端里用 ohp check 拉取）")


def _watch_daemon(fp) -> None:
    from apscheduler.schedulers.blocking import BlockingScheduler

    console.ok("watch 守护进程启动 · 每 30 分钟拉取一次新命中 · Ctrl-C 退出")
    console.note("stdio 无服务端推送，采用客户端拉取（check_watches）")

    def tick():
        ts = dt.datetime.now().strftime("%H:%M:%S")
        with session_scope() as s:
            res = service.check_watches(s, fp.id)
        if res.get("baseline_count"):
            console.notif(f"[{ts}] 首次检查：现在匹配 {res['baseline_count']} 条，都是已有岗位，不是新发")
            _print_check_results(res)
        elif res["new_matches"]:
            console.notif(f"[{ts}] {res['new_matches']} 个新命中！")
            _print_check_results(res)
        else:
            console.out(f"[{ts}] 暂无新命中。")

    sched = BlockingScheduler(timezone="UTC")
    sched.add_job(tick, "interval", minutes=30, next_run_time=dt.datetime.now())
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        console.out("watch 守护进程已停止。")


# --- check (pull new hits) ----------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def check() -> None:
    """Pull new matches since your last check (client-pull; stdio has no server push)."""
    init_db()
    _banner()
    fp = client.load_or_create_fingerprint()
    console.cmd("ohp check")
    with session_scope() as s:
        res = service.check_watches(s, fp.id)
    if res["watches"] == 0:
        console.out("尚未注册常驻意向。先运行 ohp watch。")
        return
    if res["new_matches"] == 0 and not res.get("baseline_count"):
        console.out(f"{res['watches']} 个常驻意向 · 暂无新命中。")
        return
    if res.get("baseline_count"):
        console.notif(f"首次检查：现在匹配 {res['baseline_count']} 条，都是已有岗位，不是新发")
    if res["new_matches"]:
        console.notif(f"{res['new_matches']} 个新命中")
    _print_check_results(res)


def _print_check_results(res: dict) -> None:
    printed = 0
    for r in res["results"]:
        for m in [*(r.get("baseline_postings") or []), *r["new_matches"]]:
            _print_job(m)
            printed += 1
    if printed:
        _maybe_star_hint()


# --- check-company --------------------------------------------------------------
@app.command(name="card", rich_help_panel=FIND_PANEL)
def card(
    job_id: str = typer.Argument(..., help="A job id from search, e.g. waymo:8418200."),
    lang: str = typer.Option("zh", "--lang", help="zh or en."),
    html_out: str = typer.Option(None, "--html", help="Also write the card as a self-contained web page to this file (open it, print to PDF, share it)."),
    as_json: bool = typer.Option(False, "--json", help="Print the raw facts as JSON."),
) -> None:
    """岗位体检单: everything measured about one posting (still there, how long up, the employer's last 30 days, pay, requirements). Never a verdict."""
    import json as _json
    from pathlib import Path as _Path

    from . import cards

    if lang not in ("zh", "en"):
        console.error("ERR_BAD_QUERY", "--lang must be zh or en.")
        raise typer.Exit(2)
    init_db()
    with session_scope() as s:
        try:
            res = cards.check_posting(s, job_id)
        except OpenHireError as e:
            if as_json:
                print(_json.dumps(e.as_dict(), ensure_ascii=False))
            else:
                console.error(e.code, e.message)
            raise typer.Exit(2)
    if html_out:
        _Path(html_out).write_text(cards.render_html(res, lang), encoding="utf-8")
    if as_json:
        print(_json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    print(res["card"][lang])
    if html_out:
        console.note(f"网页版已写入 {html_out}（本机文件，没有上传到任何地方）")


@app.command(name="dashboard", rich_help_panel=FIND_PANEL)
def dashboard_cmd(
    fingerprint: str = typer.Option(None, "--fingerprint", help="The anonymous fingerprint your assistant uses for watches and noted postings. Default: the only one in this machine's index, or this CLI's own."),
    out: str = typer.Option(None, "--out", help="Where to write the page. Default: dashboard.html in the OpenHire home folder."),
    lang: str = typer.Option("zh", "--lang", help="zh or en."),
    open_it: bool = typer.Option(False, "--open", help="Open the page in the browser when done."),
) -> None:
    """求职看板: one local page with the postings you applied to (still up or taken down) and your watches. Nothing is uploaded."""
    from pathlib import Path as _Path

    from . import dashboard
    from .config import CLIENT_HOME

    if lang not in ("zh", "en"):
        console.error("ERR_BAD_QUERY", "--lang must be zh or en.")
        raise typer.Exit(2)
    init_db()
    with session_scope() as s:
        fp = (fingerprint or "").strip()
        if not fp:
            known = dashboard.known_fingerprints(s)
            mine = client.load_fingerprint()
            if len(known) == 1:
                fp = known[0]
            elif mine is not None and (mine.id in known or not known):
                fp = mine.id
            elif not known:
                fp = client.load_or_create_fingerprint().id
            else:
                console.error("ERR_BAD_QUERY", "This index holds several fingerprints; pass one with --fingerprint: " + ", ".join(known[:10]))
                raise typer.Exit(2)
        try:
            data = dashboard.build(s, fp)
        except OpenHireError as e:
            console.error(e.code, e.message)
            raise typer.Exit(2)
    target = _Path(out) if out else _Path(CLIENT_HOME) / "dashboard.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dashboard.render_html(data, lang), encoding="utf-8")
    c = data["applications"]["counts"]
    console.ok(f"看板已写入 {target}")
    console.out(f"记下的岗位 {c['total']} 条（在架 {c['open']}，已下架 {c['closed']}，30 天没出现 {c['not_verified_recently']}）· 盯岗 {len(data['watches'])} 个")
    console.note("本机文件，没有上传到任何地方；生成它不会消耗盯岗的「新出现」列表")
    if open_it:
        import webbrowser
        webbrowser.open(target.resolve().as_uri())


@app.command(name="check-company", rich_help_panel=FIND_PANEL)
def check_company(
    company: str = typer.Argument(None, help="Employer id or any part of the name, either language."),
    domain: str = typer.Option(None, "--domain", help="The employer's own web domain, e.g. unitree.com."),
    jd: typer.FileText = typer.Option(None, "--jd", help="A file with the posting text, for the red-flag check."),
    job: str = typer.Option(None, "--job", help="A job id from search: the employer and the posting text come from the index."),
    message: typer.FileText = typer.Option(None, "--message", help="A file with what the other side sent you (chat, private message): scanned here for scam lures and outsourcing words, not kept."),
    contact_email: str = typer.Option(None, "--contact-email", help="The address the other side wrote from (never your own): only its domain is used."),
    applied_on: str = typer.Option(None, "--applied-on", help="The day you applied, YYYY-MM-DD: put next to the domain's registration date."),
    offline: bool = typer.Option(False, "--offline", help="Skip the network checks."),
    as_json: bool = typer.Option(False, "--json", help="Print the raw result as JSON (for scripts/run_local_tasks.py)."),
) -> None:
    """Facts about one employer with sources and times: index, domain age, site history, ICP, sanctions, public events, register. Never a verdict."""
    import json as _json

    init_db()
    if not as_json:
        _banner()
        console.cmd(f"ohp check-company {company or ''}" + (f" --domain {domain}" if domain else "") + (f" --job {job}" if job else ""))
    text = jd.read() if jd else None
    msg = message.read() if message else None
    with session_scope() as s:
        try:
            res = service.employer_check(s, company=company, domain=domain, posting_text=text, run_network=not offline,
                                         job_id=job, message_text=msg, applied_on=applied_on, contact_email=contact_email)
        except OpenHireError as e:
            if as_json:
                print(_json.dumps(e.as_dict(), ensure_ascii=False))
            else:
                console.error(e.code, e.message)
            raise typer.Exit(2)
    if as_json:
        print(_json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    console.out(f"{res.get('company') or company or ''}  域名 {res.get('domain') or '（未知）'}")
    mark = {"verified": "✓", "not_verified": "✗", "unavailable": "?", "not_applicable": "-", "pending_user": "…"}
    for item in res["checks"]:
        console.out(f"  {mark.get(item['status'], '?')} {item['label']}：{item['note']}  [{item['source']}]")
    side = res.get("dates_side_by_side")
    if side:
        console.out("  日期并排：" + "；".join(f"{r['zh']} {r['date']}" for r in side["rows"]))
        console.note(side["zh"])
    for p in res.get("pending_user", []):
        console.note(f"待你补查：{p['label']}。{p['why_pending']}")
        for how in p["how"]:
            console.out(f"    - {how['steps']}")
    console.note("这是带出处和时间的事实清单，不是对这家公司的判断；逐项看，不要加总。")


# --- org-events-audit (maintainer, reports/077) ------------------------------------------
@app.command(name="org-events-audit", rich_help_panel=INDEX_PANEL)
def org_events_audit(
    file: str = typer.Option(None, "--file", help="Audit a local copy of org_events.json instead of downloading."),
    fresh: bool = typer.Option(False, "--fresh", help="Download the file again; the copy it replaces is kept as the baseline."),
    baseline: str = typer.Option(None, "--baseline", help="An earlier copy of org_events.json: check every one of its event_ids is still there."),
    expect_at_least: int = typer.Option(None, "--expect-at-least", help="The event count the producer announced (e.g. 91)."),
    must_include: list[str] = typer.Option(None, "--must-include", help="An event_id that must be present; repeat for several."),
    as_json: bool = typer.Option(False, "--json", help="Print the audit as JSON (for scripts/run_local_tasks.py)."),
) -> None:
    """Maintainer: check EarlyTip's org_events export against its published spec from the reader's side. Changes nothing."""
    import json as _json
    from pathlib import Path as _Path

    from .verify import org_events

    if file:
        data = org_events.parse(_Path(file).read_text(encoding="utf-8"))
    else:
        if fresh:
            cache = org_events._cache_path()
            if cache.exists():
                # Keep what is being replaced: it is the baseline for the append-only check.
                cache.replace(org_events.previous_cache_path())
        data = org_events.load()
    if "error" in data:
        if as_json:
            print(_json.dumps({"error": data["error"], "schema_version": data.get("schema_version")}, ensure_ascii=False))
        else:
            console.error("ERR_ORG_EVENTS", f"could not read the export: {data['error']}")
        raise typer.Exit(2)
    out = org_events.audit(data)
    out["downloaded"] = data.get("downloaded")
    base_path = _Path(baseline) if baseline else org_events.previous_cache_path()
    if baseline or expect_at_least is not None or must_include or (fresh and base_path.exists()):
        base = org_events.parse(base_path.read_text(encoding="utf-8")) if base_path.exists() else {"events": []}
        if "error" in base:
            base = {"events": []}
        out["comparison"] = org_events.compare(base, data, expect_at_least, tuple(must_include or ()))
        out["comparison"]["baseline_file"] = str(base_path) if base_path.exists() else None
    if as_json:
        print(_json.dumps(out, ensure_ascii=False, indent=2))
        return
    _banner()
    console.out(f"schema_version {out['schema_version']}  generated_at {out['generated_at']}  "
                f"declared {out['event_count_declared']}  actual {out['event_count_actual']}")
    console.out(f"retracted {out['retracted']}  backfilled {out['backfilled']}  unverified {out['unverified']}  "
                f"company_null {out['company_null']}  with event_date {out['with_event_date']}  "
                f"with amount {out['with_amount']}  with related {out['with_related']}")
    console.out("event_types: " + ", ".join(f"{k} {v}" for k, v in out["event_types"].items()))
    console.out("sources: " + ", ".join(f"{k} {v}" for k, v in list(out["sources"].items())[:15]))
    console.out("no-link sources: " + (", ".join(f"{k} {v}" for k, v in out["no_link_sources"].items()) or "none"))
    for kind, ids in out["problems"].items():
        console.out(f"  {kind}: {len(ids)}  {' '.join(ids[:8])}")
    console.note(f"problem_count {out['problem_count']}（不含 company_null 与 *_not_in_title：前者规格允许，后者只能对标题查）")
    cmp_ = out.get("comparison")
    if cmp_:
        console.out(f"baseline {cmp_['baseline_count']}（{cmp_['baseline_generated_at']}）→ now {cmp_['current_count']}："
                    f"missing {len(cmp_['baseline_ids_missing'])}，added {cmp_['added_since_baseline']}"
                    f"（backfilled {cmp_['added_backfilled']}）"
                    + (f"；count_ok {cmp_['count_ok']}（≥ {cmp_['expected_at_least']}）" if "count_ok" in cmp_ else "")
                    + (f"；must_include_missing {cmp_['must_include_missing']}" if "must_include_missing" in cmp_ else ""))


# --- add-employer / remove-employer (the user's own index, 0.8.13) --------------------
@app.command(name="add-employer", rich_help_panel=FIND_PANEL)
def add_employer(
    url: str = typer.Argument(..., help="The employer's careers URL on Greenhouse / Lever / Ashby / Moka / 北森 / Workable / SmartRecruiters / Workday / Rippling / Personio."),
    name: str = typer.Option(None, "--name", help="Display name for the employer (defaults to the board's tenant)."),
    as_json: bool = typer.Option(False, "--json", help="Print the raw result as JSON."),
) -> None:
    """Add one employer's board to this machine's index and crawl it now (kept across refreshes, never published)."""
    import json as _json

    init_db()
    if not as_json:
        _banner()
        console.cmd(f"ohp add-employer {url}" + (f" --name {name}" if name else ""))
    with session_scope() as s:
        try:
            res = service.add_employer(s, url=url, name=name)
        except OpenHireError as e:
            if as_json:
                print(_json.dumps(e.as_dict(), ensure_ascii=False))
            else:
                console.error(e.code, e.message)
            raise typer.Exit(2)
    if as_json:
        print(_json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    if not res.get("added"):
        console.note(res.get("hint") or res.get("reason") or "")
        return
    console.ok(f"已加入本机索引：{res['company']}（{res['company_id']}，{res['vendor']}:{res['tenant']}）· 板上 {res['count_on_board']} 条，入库 {res['jobs_indexed']} 条")
    console.note("只在这台电脑的索引里，每周刷新会保留，公开快照里永远没有它；`ohp remove-employer <id>` 可移除。")
    console.note(f"想让它进公开索引，开一个 issue：{res['suggest_for_public_index']}")


@app.command(name="remove-employer", rich_help_panel=FIND_PANEL)
def remove_employer(
    company: str = typer.Argument(..., help="The company_id add-employer printed, or part of the name."),
    as_json: bool = typer.Option(False, "--json", help="Print the raw result as JSON."),
) -> None:
    """Remove an employer you added (and its postings) from this machine's index."""
    import json as _json

    init_db()
    with session_scope() as s:
        try:
            res = service.remove_employer(s, company=company)
        except OpenHireError as e:
            if as_json:
                print(_json.dumps(e.as_dict(), ensure_ascii=False))
            else:
                console.error(e.code, e.message)
            raise typer.Exit(2)
    if as_json:
        print(_json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    console.ok(f"已移除：{res['company']}（{res['company_id']}），连同 {res['jobs_removed']} 条岗位")


# --- read-board -------------------------------------------------------------------
@app.command(name="read-board", rich_help_panel=FIND_PANEL)
def read_board(
    url: str = typer.Argument(..., help="The employer's careers URL on Greenhouse / Lever / Ashby / Moka / 北森 / Workable / SmartRecruiters / Workday / Rippling / Personio."),
    location: str = typer.Option(None, "--location", help="Only postings whose location contains this (either language)."),
    title: str = typer.Option(None, "--title", help="Comma-separated title words, ANY match, e.g. partner,ecosystem / 招聘,hr."),
    limit: int = typer.Option(30, "--limit", help="How many to print."),
    as_json: bool = typer.Option(False, "--json", help="Print the raw result as JSON (for scripts/run_local_tasks.py)."),
) -> None:
    """Read one employer's public board live, indexed or not, any sector. Nothing is stored."""
    import json as _json

    init_db()
    if not as_json:
        _banner()
        console.cmd(f"ohp read-board {url}" + (f" --location {location}" if location else "") + (f" --title {title}" if title else ""))
    terms = [t.strip() for t in title.split(",") if t.strip()] if title else None
    with session_scope() as s:
        try:
            res = service.read_board(s, url=url, location=location, title=terms, limit=limit)
        except OpenHireError as e:
            if as_json:
                print(_json.dumps(e.as_dict(), ensure_ascii=False))
            else:
                console.error(e.code, e.message)
            raise typer.Exit(2)
    if as_json:
        print(_json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    where = f"索引里有：{res['in_index']['company_id']}" if res["in_index"] else "不在索引里，现读"
    if not res["ok"]:
        console.error("board", f"{res['vendor']}:{res['tenant']} 没有答复（HTTP {res['status']}，{res.get('error') or ''}）；这说明不了雇主什么")
        raise typer.Exit(1)
    console.out(f"{res['vendor']}:{res['tenant']}  板上 {res['count_on_board']} 条，匹配 {res['total_matching']} 条（{where}）")
    for p in res["postings"]:
        age = f"{p['days_open']} 天" if p["days_open"] is not None else "板上无日期"
        console.out(f"  {p['datePosted'] or '----------'}  {age:>8}  {p['title']}  [{p['location'] or ''}]")
        console.out(f"      {p['apply_channel']}")
    if res["truncated"]:
        console.note(f"还有 {res['total_matching'] - len(res['postings'])} 条没打印，加 --limit。")
    console.note(res["note"])


# --- portals ----------------------------------------------------------------------
@app.command(name="portals", rich_help_panel=FIND_PANEL)
def portals(
    sector: str = typer.Option(None, "--sector", help="autonomous_driving / embodied_ai / ai_infra / semiconductors / battery / aerospace / finance (自动驾驶 / 具身 / 大模型 / 芯片 / 电池 / 航天 / 金融); all when left out."),
    as_json: bool = typer.Option(False, "--json", help="Print the directory as JSON."),
    html_out: str = typer.Option(None, "--html", help="Write the directory as an HTML page to this path (docs/portals.html)."),
) -> None:
    """Employers OpenHire cannot read (Feishu, BOSS直聘, pages without a list), with their own careers links."""
    import json as _json

    if html_out:
        from pathlib import Path

        from .portals_page import render

        Path(html_out).write_text(render(), encoding="utf-8")
        print(html_out)
        return
    try:
        res = service.list_portals(sector)
    except OpenHireError as e:
        if as_json:
            print(_json.dumps(e.as_dict(), ensure_ascii=False))
        else:
            console.error(e.code, e.message)
        raise typer.Exit(2)
    if as_json:
        print(_json.dumps(res, ensure_ascii=False, indent=2))
        return
    _banner()
    console.cmd("ohp portals" + (f" --sector {sector}" if sector else ""))
    console.out(f"{res['count']} 家公司的岗位放在 OpenHire 读不了的地方；下面是它们自己的招聘页：")
    for p in res["portals"]:
        console.out(f"  {p['name']}  [{p['sector_zh']}]  核对 {p['last_checked']}")
        console.out(f"      {p['careers_url']}")
        console.out(f"      {p['visible_without_login_zh'] or ''}")
    console.note(res["note_zh"])


# --- apply --------------------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def apply(
    job_id: str = typer.Argument(..., help="Job id from search / check."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the authorization prompt."),
    no_open: bool = typer.Option(False, "--no-open", help="Don't open the browser."),
) -> None:
    """Apply to a job: summary → authorize → open the employer's own form → record receipt."""
    init_db()
    _banner()
    fp = client.load_or_create_fingerprint()

    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            console.error("ERR_JOB_NOT_FOUND", f"没有找到职位：{job_id}")
            raise typer.Exit(1)
        company = s.get(Company, job.company_id)
        summary = {
            "company": company.name if company else job.company_id,
            "title": job.title,
            "remote_policy": job.remote_policy,
            "salary_min": job.salary_min, "salary_max": job.salary_max,
            "salary_currency": job.salary_currency,
            "salary_period": getattr(job, "salary_period", None) or "annual",
            "skills": list(job.skills or []),
            "ghost_score": round(job.ghost_score, 4) if job.ghost_score is not None else None,
            "apply_channel": job.apply_channel,
            "description": job.description_raw or "",
        }

    console.cmd(f"ohp apply {job_id}")
    _print_apply_summary(summary)

    # The apply form (esp. Greenhouse embed) shows NO JD — the summary above restores it.
    if not console.confirm(
        "以你本人身份、走雇主官方通道投递 · 简历不经过服务器 → 授权",
        assume_yes=yes,
    ):
        console.out("已取消，未投递。")
        raise typer.Exit(0)

    with session_scope() as s:
        try:
            res = service.apply(s, job_id, fp.id, True)
        except OpenHireError as e:
            console.error(e.code, e.message)
            raise typer.Exit(1)

    client.append_receipt({
        "receipt_id": res["receipt_id"],
        "job_id": job_id,
        "company": summary["company"],
        "title": summary["title"],
        "apply_channel": res["apply_channel"],
        "fingerprint": fp.id,
        "resume_transmitted": res["resume_transmitted"],
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    })

    # This is the only place where a string from a third party's API becomes an action on
    # the user's machine. The URL came out of an employer's ATS response; if it is not on
    # a host we recognise, print it and let the user decide rather than launching it.
    from .ats import apply_url_is_trusted
    from .ats.self_reported import trusted_hosts

    url = res["apply_channel"]
    # A self-reported roster's apply link may be on the employer's own verified domain
    # (ats/self_reported.py); every other vendor has fixed ATS hosts. Job ids are
    # "<company_id>:<ats_job_id>", so the employer is the prefix.
    trusted = apply_url_is_trusted(url, extra_hosts=trusted_hosts(str(job_id).split(":", 1)[0]))
    opened = False
    if not no_open and trusted:
        try:
            opened = bool(webbrowser.open(url))
        except Exception:
            opened = False

    # v0.1: response_sla_days is NULL, so omit the SLA segment (per README).
    console.ok("已直达雇主 ATS · 来源 = 你自己")
    console.out(f"receipt {res['receipt_id']} · 简历未经服务器（resume_transmitted=false）")
    if opened:
        console.out(f"申请页（已在浏览器打开）：{url}")
    elif not trusted:
        console.error(
            "ERR_UNTRUSTED_APPLY_URL",
            "这个岗位的申请链接不在我们认识的招聘系统域名里，所以没有自动打开。",
        )
        console.out(f"链接原文（请自己核对后再打开）：{url}")
        console.note("更稳妥的做法：直接去这家公司官网的招聘页找同一个岗位。")
    else:
        console.out(f"申请页（请手动打开）：{url}")


def _print_apply_summary(s: dict) -> None:
    sal = "薪资未公开"
    if s.get("salary_min") or s.get("salary_max"):
        cur = s.get("salary_currency") or ""
        per = _salary_period_suffix(s.get("salary_period"))
        sal = f"{cur} {s.get('salary_min')}–{s.get('salary_max')}{per}"
    ghost = s.get("ghost_score")
    c.print()
    c.print(f"  [accent]⬥ {s['company']} · {s['title']}[/]")
    c.print(f"     [out]{s.get('remote_policy')} · {sal} · ghost_score={ghost}[/]")
    if s.get("skills"):
        c.print(f"     [muted]技能：{', '.join(s['skills'][:12])}[/]")
    points = _jd_points(s.get("description", ""))
    if points:
        c.print("     [muted]JD 要点：[/]")
        for p in points:
            c.print(f"       [out]· {p}[/]")
    c.print()


def _jd_points(desc: str, n: int = 3, width: int = 100) -> list[str]:
    """A few readable lines from the JD (the apply form itself shows none)."""
    lines = [ln.strip(" •-\t") for ln in (desc or "").splitlines() if ln.strip()]
    out = []
    for ln in lines:
        if len(ln) < 25:  # skip headers/short fragments
            continue
        out.append(ln[:width] + ("…" if len(ln) > width else ""))
        if len(out) >= n:
            break
    return out


# --- status -------------------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def status() -> None:
    """Show your local identity — fingerprint, standing watches, application receipts."""
    init_db()
    _banner()
    fp = client.load_fingerprint()
    if fp is None:
        console.out("尚无技能指纹。运行 ohp init --scan <目录> 生成（或 apply/watch 会自动创建匿名指纹）。")
    else:
        langs = " · ".join(f"{l.title()} {p}%" for l, p in list(fp.language_pct.items())[:4])
        console.out(f"指纹 {fp.id}" + (f" · {langs}" if langs else ""))
        if fp.skills:
            console.out(f"技能：{', '.join(fp.skills)}")

    with session_scope() as s:
        fid = fp.id if fp else None
        watches = list(
            s.execute(select(Watch).where(Watch.fingerprint == fid, Watch.active.is_(True))).scalars()
        ) if fid else []
        n_live = s.scalar(
            select(func.count()).select_from(Job).where(Job.delisted_at.is_(None))
        ) or 0
        n_companies = s.scalar(select(func.count()).select_from(Company)) or 0

    c.print()
    c.print(f"  [muted]常驻意向（{len(watches)}）[/]")
    for w in watches:
        console.out(f"{w.watch_id} · {w.filters}")
    receipts = client.load_receipts()
    c.print(f"  [muted]投递回执（{len(receipts)}）[/]")
    for r in receipts[-10:]:
        console.out(f"{r['receipt_id']} · {r['company']} · {r['title'][:44]} · {r['created_at'][:10]}")
    c.print()
    console.note(f"索引：{n_companies} 家公司 · {n_live} 条在架（ohp index-status 看协议字段覆盖）")


# --- doctor -------------------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def doctor() -> None:
    """Why is nothing happening? Check uv, the index, and every client config we can read."""
    from .doctor import run_checks

    _banner()
    console.cmd("ohp doctor")
    findings = run_checks()
    for f in findings:
        if f.level == "fail":
            console.error("ERR_SETUP", f.text)
        elif f.level == "warn":
            console.note(f.text)
        else:
            console.ok(f.text)
        if f.action:
            c.print(f"     [out]→ {f.action}[/]")
    c.print()
    bad = sum(1 for f in findings if f.level == "fail")
    if bad:
        console.note(f"{bad} 项需要处理。修好之后再跑一次 `ohp doctor`。")
        raise typer.Exit(code=1)
    # The switch we cannot see is the one that bites, so end on a test the user can run
    # in the client itself rather than on a green tick from us.
    console.ok("本机这边没问题了。")
    console.note("最后一步在客户端里验：对你的助手说「用 openhire 查一下 Anthropic 在招哪些岗位」。"
                 "它说不知道这个工具 = 没启用，不是没数据。")


# --- index-status -------------------------------------------------------------
@app.command(name="index-status", rich_help_panel=INDEX_PANEL)
def index_status() -> None:
    """Show the local index — companies, live jobs, protocol-field coverage."""
    init_db()
    _banner()
    now = dt.datetime.now(dt.timezone.utc)
    with session_scope() as session:
        n_companies = session.scalar(select(func.count()).select_from(Company)) or 0
        n_jobs = session.scalar(select(func.count()).select_from(Job)) or 0
        n_live = session.scalar(
            select(func.count()).select_from(Job).where(Job.delisted_at.is_(None))
        ) or 0
        n_delisted = n_jobs - n_live

        # Protocol-field coverage on live jobs (五协议字段全部有值; sla NULL is legal).
        live = select(func.count()).select_from(Job).where(Job.delisted_at.is_(None))
        cov_verified = session.scalar(live.where(Job.verified_at.isnot(None))) or 0
        cov_source = session.scalar(live.where(Job.source.isnot(None))) or 0
        cov_apply = session.scalar(
            live.where(Job.apply_channel.isnot(None), Job.apply_channel != "")
        ) or 0
        cov_ghost = session.scalar(live.where(Job.ghost_score.isnot(None))) or 0

        remote = session.scalar(
            live.where(Job.remote_policy == "remote")
        ) or 0

        by_vendor = session.execute(
            select(Company.ats_vendor, func.count()).group_by(Company.ats_vendor)
        ).all()

    console.out(f"公司 {n_companies} · 在架职位 {n_live} · 已下架 {n_delisted} · 总计 {n_jobs}")
    console.out("按 ATS：" + " · ".join(f"{v}={n}" for v, n in by_vendor))
    console.out(f"远程职位（remote_policy=remote）：{remote}")
    c.print()
    c.print("  [muted]五协议字段覆盖（在架）[/]")
    _cov("① verified_at", cov_verified, n_live)
    _cov("② source     ", cov_source, n_live)
    _cov("③ ghost_score", cov_ghost, n_live)
    c.print(f"  [ok]✓[/] ④ response_sla_days  [out]NULL（v0.1 合法：雇主认领后才有）[/]")
    _cov("⑤ apply_channel", cov_apply, n_live)


def _cov(label: str, have: int, total: int) -> None:
    full = have == total and total > 0
    glyph = "[ok]✓[/]" if full else "[risk]![/]"
    pct = (have / total * 100) if total else 0
    c.print(f"  {glyph} {label}  [out]{have}/{total} ({pct:.1f}%)[/]")


# --- fix-apply-channels -------------------------------------------------------
@app.command(name="fix-apply-channels", rich_help_panel=INDEX_PANEL)
def fix_apply_channels() -> None:
    """Regenerate every apply_channel so it deep-links to the specific job.

    Employer-embedded ATS pages (on the company's own domain) often fail to direct-link;
    those are replaced with a canonical, guaranteed-deep-linking ATS apply URL.
    """
    from .pipeline import regenerate_apply_channels

    init_db()
    _banner()
    console.cmd("ohp fix-apply-channels")
    stats = regenerate_apply_channels()
    console.ok(
        f"检查 {stats.jobs_total} 条 · 重写 {stats.jobs_rewritten} · "
        f"回退到 ATS 官方托管页 {stats.jobs_fallback}"
    )
    console.out(
        f"嵌入式（雇主自建页）公司 {len(stats.embed_companies)} 家 · "
        f"涉及 {stats.embed_jobs} 条职位"
    )
    if stats.embed_companies:
        console.note("嵌入式公司：" + ", ".join(stats.embed_companies))


# --- extract-sample -----------------------------------------------------------
@app.command(name="extract-sample", rich_help_panel=LAB_PANEL)
def extract_sample(
    n: int = typer.Option(100, "--n", help="How many jobs to sample."),
    workers: int = typer.Option(8, "--workers", help="Concurrent API calls."),
) -> None:
    """Run DeepSeek on N jobs and compare against the heuristic (no DB writes)."""
    from .pipeline import run_sample_comparison
    from .pipeline.rebuild import cost_cny  # noqa
    from sqlalchemy import func as _f

    init_db()
    _banner()
    console.cmd(f"ohp extract-sample --n {n}")
    _refuse_deepseek_at_full_price()
    console.out(f"用 DeepSeek deepseek-chat 抽取 {n} 条并与启发式对比…")
    try:
        rep = run_sample_comparison(n, workers)
    except RuntimeError as e:
        console.error("ERR_DEEPSEEK_KEY_MISSING", str(e))
        raise typer.Exit(1)

    with session_scope() as s:
        total_jobs = s.scalar(_f.count(Job.id)) or 0

    c.print()
    c.print("  [muted]样本对比（启发式 → DeepSeek）[/]")
    console.out(f"成功 {rep.ok}/{rep.n} · 失败 {rep.failed}")
    console.out(f"平均技能数：启发式 {rep.heur_skill_avg:.2f} → DeepSeek {rep.llm_skill_avg:.2f}")
    console.out(f"新增/更细技能：{rep.llm_broader} 条 · 收窄（去掉疑似误标）：{rep.llm_narrower} 条 "
                f"· 其中清空非技术岗误标：{rep.llm_emptied} 条")
    console.out(f"remote_policy 改变（仅填补 unknown，不覆盖 ATS 权威值）：{rep.remote_changed} 条")
    console.out(f"薪资：新增 {rep.salary_added} · 丢失 {rep.salary_removed}（合并策略下应为 0）")
    c.print()
    c.print("  [muted]示例（title · 启发式 skills → DeepSeek skills · remote）[/]")
    for ex in rep.examples[:8]:
        c.print(f"  [accent]⬥[/] [text]{ex['company']}[/] {ex['title']}")
        c.print(f"     [out]{ex['heur_skills']} → {ex['llm_skills']}"
                f"  · remote {ex['heur_remote']}→{ex['llm_remote']}[/]")

    c.print()
    c.print("  [risk]预算[/]")
    console.out(f"本次样本 {rep.ok} 条实际用量：input {rep.prompt_tokens} · output {rep.completion_tokens} tokens")
    console.out(f"本次样本成本：CNY {rep.cost:.4f}")
    full = rep.extrapolate(total_jobs)
    ceiling = _cfg_ceiling()
    console.out(f"外推全量 {total_jobs} 条预计成本：CNY {full:.2f}（上限 CNY {ceiling:.0f}）")
    if full >= ceiling:
        console.error("ERR_BUDGET_OVER_CEILING",
                      f"预计 CNY {full:.2f} ≥ CNY {ceiling:.0f}——已停下，请确认后再跑全量。")
    else:
        console.note(f"预计低于上限。确认质量后运行 `ohp extract-rebuild` 跑全量（CNY {ceiling:.0f} 硬停）。")


# --- extract-compare ----------------------------------------------------------
@app.command(name="extract-compare", rich_help_panel=LAB_PANEL)
def extract_compare(
    n: int = typer.Option(100, "--n", help="Jobs to sample (all backends see the same set)."),
    cn_min: int = typer.Option(30, "--cn-min", help="Minimum Chinese-language JDs in the sample."),
    workers: int = typer.Option(4, "--workers", help="Concurrent API calls (kept conservative)."),
    models: str = typer.Option(
        "glm-5.3-flash,glm-5.3", "--models",
        help="Comma-separated GLM model ids to bake off against the stored DeepSeek run.",
    ),
    out: str = typer.Option(None, "--out", help="Write the full per-job diff to this JSON file."),
) -> None:
    """Bake off GLM models against the DeepSeek extraction already in the index.

    No DB writes and no cash: the incumbent's answers are already stored, so only the
    challengers make API calls — and those run on the prepaid coding plan.
    """
    import json as _json
    from pathlib import Path

    from .pipeline.rebuild import run_backend_comparison

    init_db()
    _banner()
    console.cmd(f"ohp extract-compare --n {n} --cn-min {cn_min}")
    backends = tuple(("glm", m.strip()) for m in models.split(",") if m.strip())
    try:
        rep = run_backend_comparison(n, cn_min, backends, workers)
    except RuntimeError as e:
        console.error("ERR_EXTRACTOR_KEY_MISSING", str(e))
        raise typer.Exit(1)

    console.out(f"样本 {rep.n} 条（中文 JD {rep.cn} 条）· 基准 = 库内 deepseek 抽取结果")
    console.out(f"deepseek 平均技能数 {rep.ds_avg_skills:.2f}（中文岗 {rep.ds_cn_avg_skills:.2f}）")
    c.print()
    c.print("  [muted]模型对比（对同一批岗，与库内 deepseek 相比）[/]")
    for r in rep.results:
        console.out(
            f"{r.model}: 成功 {r.ok}/{rep.n} 失败 {r.failed} · "
            f"平均技能 {r.avg_skills:.2f} · Jaccard {r.avg_jaccard:.3f} · "
            f"耗时 {r.seconds:.0f}s（{r.secs_per_job:.2f}s/岗）"
        )
        console.out(
            f"    一致 {r.same} · 更全 {r.superset} · 更少 {r.subset}"
            f"（其中清空 {r.emptied}） · 各有取舍 {r.overlap}"
        )
        console.out(
            f"    中文岗 {r.cn_ok} 条：平均技能 {r.cn_avg_skills:.2f}"
            f"（deepseek {r.cn_ds_skill_total / r.cn_ok if r.cn_ok else 0:.2f}）"
            f" · Jaccard {r.cn_avg_jaccard:.3f} · 清空 {r.cn_emptied}"
        )
        console.out(f"    tokens: in {r.prompt_tokens} / out {r.completion_tokens} · 现金成本 CNY 0.00（套餐内）")

    if out:
        Path(out).write_text(
            _json.dumps(rep.jobs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        console.note(f"逐岗差异已写入 {out}")


def _cfg_ceiling() -> float:
    from . import config
    return config.EXTRACTION_COST_CEILING_CNY


def _refuse_deepseek_at_full_price(also: str = "") -> None:
    """Exit before a paid DeepSeek run starts while DeepSeek bills full price (pricing.py)."""
    from .pipeline import pricing

    reason = pricing.explain()
    if reason is not None:
        console.error("ERR_DEEPSEEK_FULL_PRICE", f"{reason}{also}。")
        raise typer.Exit(1)


def _report_full_price_stop(stats, done: str) -> None:
    """A paid run stopped (or never started) because DeepSeek bills full price: say so,
    say how far it got, and exit non-zero so a chain of commands stops here too."""
    console.error("ERR_DEEPSEEK_FULL_PRICE", f"{stats.halt_reason}。")
    console.note(
        f"本次{done} {stats.updated}/{stats.total_target} · 花费 CNY {stats.cost:.2f}。"
        "进度已保存，到时运行同一条命令会从断点接着做。"
    )
    raise typer.Exit(1)


# --- extract-rebuild ----------------------------------------------------------
@app.command(name="extract-rebuild", rich_help_panel=LAB_PANEL)
def extract_rebuild(
    batch: int = typer.Option(50, "--batch", help="Jobs committed per batch (resumable)."),
    workers: int = typer.Option(8, "--workers", help="Concurrent API calls."),
    limit: int = typer.Option(None, "--limit", help="Cap jobs this run (for testing)."),
    ceiling: float = typer.Option(None, "--ceiling", help="CNY hard stop (default from config)."),
    backend: str = typer.Option("deepseek", "--backend", help="deepseek | glm (GLM runs on a prepaid coding plan: CNY 0)."),
    model: str = typer.Option(None, "--model", help="Override the backend's model id."),
    include_delisted: bool = typer.Option(False, "--include-delisted", help="Also pay for delisted postings (no search returns them)."),
) -> None:
    """Rebuild extraction with an LLM in resumable batches; hard-stops at the CNY ceiling.

    Only jobs no LLM has touched yet are targeted, so glm and deepseek never re-extract
    each other's rows. Each row is stamped with the backend that actually produced it.
    """
    from .pipeline import rebuild_extraction

    init_db()
    _banner()
    console.cmd(f"ohp extract-rebuild --backend {backend}")
    try:
        def on_batch(stx):
            console.out(
                f"进度 {stx.processed}/{stx.total_target} · 更新 {stx.updated} · "
                f"失败 {stx.failed} · 花费 CNY {stx.cost:.2f}"
            )

        stats = rebuild_extraction(batch, workers, limit, ceiling, on_batch, backend, model, include_delisted)
    except RuntimeError as e:
        console.error("ERR_EXTRACTOR_KEY_MISSING", str(e))
        raise typer.Exit(1)

    if stats.peak_blocked:
        _report_full_price_stop(stats, "更新")
    if getattr(stats, "keys_dead", False):
        # "Re-run from the checkpoint" is the wrong advice when no key can ever work.
        console.error("ERR_LLM_KEYS_DEAD", stats.halt_reason)
        console.note("这不是限流，重跑不会有任何改变。请先续订/更换 key，再重新运行。")
    elif stats.rate_limited:
        console.note(f"其中 {stats.rate_limited} 条因限流（HTTP 429）未完成，重跑会从断点续上。")
    if stats.halted and not getattr(stats, "keys_dead", False):
        console.error("ERR_BUDGET_OVER_CEILING",
                      f"{stats.halt_reason}——已在断点停下。再次运行会从未完成处续跑。")
    console.ok(
        f"完成 · 更新 {stats.updated}/{stats.total_target} · 失败 {stats.failed} · "
        f"总花费 CNY {stats.cost:.2f}（input {stats.prompt_tokens} / output {stats.completion_tokens} tok）"
    )
    console.note("原启发式值已存入 *_fallback 列，可 `ohp extract-rollback` 回滚对比。")


# --- extract-rollback ---------------------------------------------------------
@app.command(name="extract-rollback", rich_help_panel=LAB_PANEL)
def extract_rollback() -> None:
    """Restore heuristic extraction values from the fallback columns."""
    from .pipeline import rollback_extraction

    init_db()
    _banner()
    console.cmd("ohp extract-rollback")
    n = rollback_extraction()
    console.ok(f"已回滚 {n} 条至启发式抽取值。")


# --- bootstrap (first-run data) -----------------------------------------------
def _sqlite_db_path() -> str | None:
    from . import config
    url = config.DATABASE_URL
    if not url.startswith("sqlite"):
        return None
    return url.split(":///", 1)[-1]


@app.command(rich_help_panel=FIND_PANEL)
def bootstrap(
    fresh: bool = typer.Option(False, "--fresh", help="Skip the snapshot; crawl the public ATS live (heuristic, free)."),
    deepseek: bool = typer.Option(False, "--deepseek", help="Use DeepSeek extraction (needs your own DEEPSEEK_API_KEY)."),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing local index (your watches and application records are carried over)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
    snapshot_url: str = typer.Option(None, "--snapshot-url", help="Override the snapshot URL."),
    refresh: bool = typer.Option(False, "--refresh", help="After the download, read every employer's board again from this machine (20+ minutes)."),
) -> None:
    """First-run setup: get a job index so search/watch/apply work.

    Default: download the public snapshot, which is rebuilt every week from the employers'
    own systems. `--refresh` then reads every board again from this machine; `--fresh` skips
    the snapshot and crawls the public ATS from scratch. No account, no signup, no PII.
    """
    from . import config
    from .db import Company, session_scope
    from .pipeline import run_ingest
    from .pipeline.seed_runner import seed_companies
    from .pipeline.snapshot import SnapshotError, install_snapshot

    _banner()
    console.cmd("ohp bootstrap" + (" --fresh" if fresh else "") + (" --refresh" if refresh else "")
                + (" --deepseek" if deepseek else ""))
    init_db()

    db_path = _sqlite_db_path()
    with session_scope() as s:
        existing = s.query(Company).count() if hasattr(s, "query") else \
            s.execute(select(func.count()).select_from(Company)).scalar()
    if existing and not force:
        console.note(f"本地已有 {existing} 家公司的索引。要重建请加 --force，或直接 `ohp ingest` 刷新。")
        raise typer.Exit(0)

    # Choose the extractor for any live crawl in this run.
    config.EXTRACTOR = "deepseek" if deepseek else "heuristic"
    if deepseek and not config.DEEPSEEK_API_KEY:
        console.error("ERR_DEEPSEEK_KEY_MISSING",
                      "--deepseek 需要你自己的 DEEPSEEK_API_KEY（写进 .env）。不加则用免费启发式。")
        raise typer.Exit(1)
    if deepseek:
        _refuse_deepseek_at_full_price("；不加 --deepseek 则现在就能用免费启发式跑")

    # --- Pre-flight: say exactly what will happen (no account, no PII) ---
    if fresh:
        console.out("将执行（现抓模式）：")
        console.out("  · 抓取 ~96 家雇主的公开 ATS（Greenhouse/Lever/Ashby）建立本地索引")
        console.out(f"  · 抽取后端：{'DeepSeek（你的 key）' if deepseek else '启发式（本地·免费）'}")
        console.out("  · 无账号 · 无登录 · 简历/任何 PII 不参与")
    else:
        console.out("将执行（快照模式）：")
        console.out("  · 下载一份公开职位数据快照（约 55MB · 仅 jobs/companies · 无任何用户数据）")
        if refresh:
            console.out("  · 随后从这台电脑把每家雇主的招聘系统重读一遍（20 分钟以上），把在架与下线状态刷新到此刻")
        else:
            console.out("  · 快照每周由雇主自己的招聘系统重建一次；不再从这台电脑把每家重读一遍")
        console.out("  · 无账号 · 无登录 · 简历/任何 PII 不参与")
    if not console.confirm("开始", assume_yes=yes):
        console.out("已取消。")
        raise typer.Exit(0)

    # The crawl is the slow part — 20+ minutes on a cold index. It used to print nothing at
    # all, so a first-time user could not tell a working crawl from a hung one and the only
    # rational move was Ctrl-C. `ingest` already had the callback; bootstrap just never
    # passed one. One line per company, same shape as `ohp ingest`.
    def _crawl_progress(phase, company_ref, result):
        if phase == "fetch" and company_ref is not None:
            mark = "ok" if result.ok else "errmsg"
            glyph = "✓" if result.ok else "×"
            c.print(
                f"  [{mark}]{glyph}[/] [muted]{company_ref.name}[/] "
                f"[out]{'jobs=' + str(result.count) if result.ok else result.error}[/]"
            )

    if fresh:
        console.out("① 校验并注册公开 ATS 种子…")
        seed_companies()
        console.out("② 抓取入库…（每家一行，20 分钟以上属正常）")
        stats = run_ingest(respect_interval=False, on_progress=_crawl_progress)
        console.ok(f"现抓完成 · 新增 {stats.jobs_new} · 公司 {stats.companies_crawled}")
        return

    # Snapshot path
    url = snapshot_url or config.SNAPSHOT_URL
    if db_path is None:
        console.error("ERR_SNAPSHOT_NEEDS_SQLITE",
                      "快照安装仅支持 SQLite。用 Postgres 请改用 `ohp bootstrap --fresh`。")
        raise typer.Exit(1)
    console.out(f"① 下载快照：{url}")
    from .db.session import dispose_engine
    dispose_engine()  # release the SQLite file handle before overwriting it
    try:
        res = install_snapshot(url, db_path, preserve_user_state=bool(existing))
    except SnapshotError as e:
        console.error("ERR_SNAPSHOT_INVALID", str(e))
        raise typer.Exit(1)
    except Exception as e:  # network etc.
        console.error(
            "ERR_SNAPSHOT_UNREACHABLE",
            f"下载失败（{type(e).__name__}: {e}），已自动续传重试。用默认地址时 GitHub 不通会自动换国内镜像 "
            "CNB；都不通时：换个网络或经别的途径拿到 openhire-index.db.gz，再 "
            "`ohp bootstrap --snapshot-url <镜像地址或本地文件路径>`；"
            "或 `ohp bootstrap --fresh` 直接抓雇主自己的 ATS（20 分钟以上，不经 GitHub）。",
        )
        raise typer.Exit(1)
    age = f"{res.age_days} 天前" if res.age_days is not None else "未知"
    if res.source and res.source != url:
        console.out(f"GitHub 没下载成功，用的是国内镜像：{res.source}")
    console.ok(f"快照就绪 · 公司 {res.companies} · 职位 {res.jobs} · 数据截至 {res.data_as_of}（龄 {age}）")
    if not refresh:
        # Until 0.9.10 every bootstrap went on to read every employer's board from the user's
        # machine: 20 minutes and more, for data the weekly rebuild had read days earlier, and
        # one more full read of each board per new user. One employer can be brought up to
        # the minute when it matters (`ohp refresh`, or the refresh_index tool).
        console.note("要把某一家刷新到此刻：`ohp refresh <公司>`（约一分钟）；全部重读一遍：`ohp bootstrap --force --refresh` 或 `ohp ingest --all`。")
        console.note("接着可 `ohp serve` 接入 Claude Desktop，或 `ohp search …` 直接用。")
        return
    console.out("② 增量刷新（现抓一次，更新 verified_at / 下线）…每家一行，20 分钟以上属正常")
    stats = run_ingest(respect_interval=False, on_progress=_crawl_progress)
    console.ok(f"刷新完成 · 新增 {stats.jobs_new} · 更新 {stats.jobs_updated} · 下线 {stats.jobs_delisted} · 公司 {stats.companies_crawled}")
    console.note("接着可 `ohp serve` 接入 Claude Desktop，或 `ohp search …` 直接用。")


# --- snapshot-build (maintainer) ----------------------------------------------
@app.command(name="snapshot-build", rich_help_panel=INDEX_PANEL)
def snapshot_build(
    out: str = typer.Option("dist/openhire-index.db.gz", "--out", help="Output .db.gz path of the public snapshot."),
    archive_out: str = typer.Option(None, "--archive-out", help="Output .db.gz path of the full-history archive (default: openhire-archive.db.gz beside --out)."),
) -> None:
    """(Maintainer) Build the two files a GitHub Release carries: the public snapshot and the archive.

    The archive holds every public row with everything read about it; the weekly refresh
    starts from it. The snapshot is what clients download: the same rows, without the text of
    postings taken down more than 30 days before. Upload both, the archive first.

    Refuses to build if any user-state (watches/applications) would leak in, a privacy red
    line enforced in the build itself, and refuses a database that was itself installed from
    the public snapshot (it has no full history to archive).
    """
    from pathlib import Path

    from .pipeline.snapshot import TEXT_KEPT_DAYS, SnapshotError, build_snapshot

    _banner()
    console.cmd("ohp snapshot-build")
    src = _sqlite_db_path()
    if src is None:
        console.error("ERR_SNAPSHOT_NEEDS_SQLITE", "snapshot-build 需要源库为 SQLite。")
        raise typer.Exit(1)
    archive = archive_out or str(Path(out).with_name("openhire-archive.db.gz"))
    try:
        r = build_snapshot(src, out, archive)
    except SnapshotError as e:
        console.error("ERR_SNAPSHOT_REDLINE", str(e))
        raise typer.Exit(1)
    console.ok(f"归档已构建 · {r.archive_path} · {r.archive_gz_bytes / 1_000_000:.1f} MB（全部岗位的全部内容，每周流程从它起步）")
    console.ok(f"快照已构建 · {r.path} · {r.gz_bytes / 1_000_000:.1f} MB（下架超过 {TEXT_KEPT_DAYS} 天的 {r.text_dropped} 条只留一行，不留全文）")
    console.out(f"公司 {r.companies} · 职位 {r.jobs} · 数据截至 {r.data_as_of}")
    console.note("零用户态校验通过（watches/applications=0）。两个文件都要上传为 GitHub Release 资产，先传归档，再传快照。")


# --- extract-role-family ------------------------------------------------------
@app.command(name="extract-role-family", rich_help_panel=LAB_PANEL)
def extract_role_family(
    batch: int = typer.Option(100, "--batch", help="Jobs committed per batch (resumable)."),
    workers: int = typer.Option(12, "--workers", help="Concurrent API calls."),
    limit: int = typer.Option(None, "--limit", help="Cap jobs this run (for testing)."),
    ceiling: float = typer.Option(None, "--ceiling", help="CNY hard stop (default from config)."),
    heuristic: bool = typer.Option(
        False, "--heuristic",
        help="Free title-keyword pass instead of an LLM; leaves unclear jobs NULL.",
    ),
    backend: str = typer.Option("deepseek", "--backend", help="deepseek | glm (GLM runs on a prepaid coding plan: CNY 0)."),
    model: str = typer.Option(None, "--model", help="Override the backend's model id."),
    include_delisted: bool = typer.Option(False, "--include-delisted", help="Also pay for delisted postings (no search returns them)."),
) -> None:
    """Classify each job's role_family with an LLM; resumable, hard-stops at the CNY ceiling."""
    from .pipeline import rebuild_role_family

    init_db()
    _banner()

    if heuristic:
        from .pipeline import backfill_role_family_heuristic

        console.cmd("ohp extract-role-family --heuristic")
        console.out("免费标注（标题关键词）· 不调用任何付费接口 · 拿不准的留 NULL 交给 DeepSeek")
        labelled, still_null = backfill_role_family_heuristic(limit)
        console.ok(f"完成 · 标注 {labelled} · 仍为 NULL {still_null} · 花费 CNY 0.00")
        return

    console.cmd(f"ohp extract-role-family --backend {backend}")
    try:
        def on_batch(stx):
            console.out(
                f"进度 {stx.processed}/{stx.total_target} · 标注 {stx.updated} · "
                f"失败 {stx.failed} · 花费 CNY {stx.cost:.2f}"
            )

        stats = rebuild_role_family(batch, workers, limit, ceiling, on_batch, backend, model, include_delisted)
    except RuntimeError as e:
        console.error("ERR_EXTRACTOR_KEY_MISSING", str(e))
        raise typer.Exit(1)

    if stats.peak_blocked:
        _report_full_price_stop(stats, "标注")
    if stats.rate_limited:
        console.note(f"其中 {stats.rate_limited} 条因限流（HTTP 429）未完成，重跑会从断点续上。")
    if stats.halted:
        console.error("ERR_BUDGET_OVER_CEILING",
                      f"{stats.halt_reason}——已在断点停下。再次运行会从未完成处续跑。")
    console.ok(
        f"完成 · 标注 {stats.updated}/{stats.total_target} · 失败 {stats.failed} · "
        f"总花费 CNY {stats.cost:.2f}（input {stats.prompt_tokens} / output {stats.completion_tokens} tok）"
    )


# --- reclassify-hr ------------------------------------------------------------
@app.command(name="reclassify-hr", rich_help_panel=LAB_PANEL)
def reclassify_hr_cmd() -> None:
    """File every posting whose title names an HR / recruiting / people job under role_family
    "hr" (free, deterministic, idempotent; the weekly snapshot refresh runs it)."""
    from .pipeline import reclassify_hr

    init_db()
    console.cmd("ohp reclassify-hr")
    moved = reclassify_hr()
    total = sum(moved.values())
    detail = "、".join(f"{k} {v}" for k, v in sorted(moved.items(), key=lambda kv: -kv[1])) or "无"
    console.ok(f"完成 · {total} 条归入 hr（原分类：{detail}）· 花费 CNY 0.00")


# --- text-rules ---------------------------------------------------------------
@app.command(name="text-rules", rich_help_panel=LAB_PANEL)
def text_rules_cmd(
    every_row: bool = typer.Option(False, "--all", help="Also the delisted rows (a scan never reads those)."),
) -> None:
    """Store on each posting what a search filters on in its text (level, years asked for,
    hiring track, open to new graduates), so a search reads the stored answer instead of the
    description. Free, deterministic, idempotent; the weekly snapshot refresh runs it. A row
    without a stored answer is still read correctly, only slower."""
    import time

    from .db import session_scope
    from .pipeline import text_rules

    init_db()
    console.cmd("ohp text-rules" + (" --all" if every_row else ""))
    started = time.monotonic()
    with session_scope() as s:
        done = text_rules.stamp_stale(s, every_row=every_row)
    console.ok(f"完成 · 核对 {done['checked']} 条 · 新算 {done['stamped']} 条 · 已是最新 {done['fresh']} 条 · "
               f"规则版本 {text_rules.RULES_VERSION} · 用时 {time.monotonic() - started:.0f} 秒 · 花费 CNY 0.00")


# --- backfill-dates -----------------------------------------------------------
@app.command(name="backfill-dates", rich_help_panel=INDEX_PANEL)
def backfill_dates() -> None:
    """Re-fetch public ATS to fill real posting dates (datePosted) + recompute ghost_score.

    Free (no LLM). Never re-extracts or touches skills/salary/remote.
    """
    from .db.migrate import ensure_schema
    from .pipeline import backfill_posting_dates

    _banner()
    console.cmd("ohp backfill-dates")
    added = ensure_schema()
    if added:
        console.note(f"已补列：{', '.join(added)}")
    done = {"n": 0}

    def on_progress(phase, cid, result):
        if phase == "fetch":
            done["n"] += 1
            console.out(f"抓取 {done['n']} · {cid} · {result.count if result.ok else 'ERR'}")

    stats = backfill_posting_dates(on_progress=on_progress)
    console.ok(
        f"完成 · 公司 {stats.companies_fetched} 抓取/{stats.companies_failed} 失败 · "
        f"真实发布日 {stats.jobs_dated} · ATS 无日期 {stats.jobs_no_ats_date} · "
        f"未匹配 {stats.jobs_unmatched} · ghost 重算 {stats.ghost_recomputed}"
    )


# --- version ------------------------------------------------------------------
@app.command(rich_help_panel=FIND_PANEL)
def version() -> None:
    """Print version."""
    c.print(f"openhire {__version__}")


# --- refresh (one employer, throttled) ----------------------------------------
@app.command(rich_help_panel=INDEX_PANEL)
def refresh(
    company: str = typer.Argument(..., help="One employer: id or any part of the name."),
    force: bool = typer.Option(False, "--force", help="Ignore the 6h throttle (you are the maintainer; the ATS is not yours)."),
) -> None:
    """Re-crawl one employer's public ATS now. ~1 minute, throttled to once per 6h."""
    console.cmd(f"ohp refresh {company}" + (" --force" if force else ""))
    from .db import session_scope

    with session_scope() as s:
        res = service.refresh_company_index(
            s, company, throttle_hours=0 if force else service.REFRESH_THROTTLE_HOURS
        )
    if not res.get("refreshed"):
        if res.get("reason") == "ambiguous_company":
            console.note(res["hint"])
            for c in res.get("candidates", []):
                c_print = f"  {c['company_id'] or '(未收录)':22} {c['name']}"
                console.out(c_print)
        elif res.get("reason") == "known_not_indexed":
            if not res.get("employer_opt_in"):
                console.note(f"{res['name']} 未收录（{res.get('reason_zh')}），没有可刷新的来源。")
            else:
                portal = res.get("careers_url") or "（招聘站地址未确认）"
                console.note(f"{res['name']} 未收录（{res.get('reason_zh')}），没有可刷新的来源。"
                             f"请直接去雇主自己的招聘站：{portal}")
        elif res.get("reason") == "ats_unreachable":
            # A failed crawl used to print the same "✓ 已刷新 · 新增 0 · 下线 0" as a
            # genuinely unchanged employer. Loud, on stderr, and non-zero exit, so a
            # batch loop cannot walk past it.
            console.error("ERR_ATS_UNREACHABLE", res["hint"])
            age = res.get("data_age_days")
            if age is not None:
                console.note(f"{res['company']} 现有数据仍是 {age} 天前的，未被本次刷新改变。")
            raise typer.Exit(code=1)
        else:
            console.note(res.get("hint", "未刷新。"))
        return
    console.ok(
        f"{res['company']} 已刷新 · 新增 {res['jobs_new']} · 更新 {res['jobs_updated']} · "
        f"下线 {res['jobs_delisted']} · 未变 {res['jobs_unchanged']}"
    )
    console.note(f"下次可刷新时间：{res['next_allowed_at']}")


# --- claim (maintainer records a verified employer claim) ----------------------
@app.command(rich_help_panel=INDEX_PANEL)
def claim(
    company: str = typer.Argument(..., help="Employer: id or any part of the name."),
    sla_days: int = typer.Option(None, "--sla-days", help="Reply window the employer commits to."),
    evergreen: list[str] = typer.Option(None, "--evergreen", help="Title they hire for continuously (repeatable)."),
    hard_to_fill: list[str] = typer.Option(None, "--hard-to-fill", help="Title that is open but hard to fill (repeatable)."),
    closed: list[str] = typer.Option(None, "--closed", help="Title they are no longer hiring for (repeatable)."),
    req_dates: bool = typer.Option(False, "--requisition-dates", help="Their ATS reports requisition-creation dates, not publish dates."),
    note: str = typer.Option("", "--note", help="How identity was verified. No names, no addresses."),
    show: bool = typer.Option(False, "--show", help="Show what is currently in effect for this employer."),
    unverify: bool = typer.Option(False, "--unverify", help="Withdraw a claim."),
) -> None:
    """(Maintainer) Record a VERIFIED employer claim — after identity proof, never payment.

    Every declared title is checked against live postings FIRST. A title that matches
    nothing is refused with suggestions, because a correction that silently does nothing is
    worse than none: the employer believes they have been heard and no one finds out.

    Titles match EXACTLY (case-folded, whitespace-normalised), never by containment:
    declaring 系统工程师 does not cover 系统工程师（主动安全）, and each variant the
    employer means must be declared on its own. When a declared title matches nothing,
    the refusal lists the near titles (containment and fuzzy) so the exact text can be
    copied from there.

    What a claim can never buy: rank, or a lower ghost_score. Both are locked pure
    functions and no branch of this command touches either.
    """
    import datetime as _dt

    from .db import session_scope
    from .seed.claims import claim_for, employer_correction

    console.cmd(f"ohp claim {company}" + (" --show" if show else "") + (" --unverify" if unverify else ""))
    ev = list(evergreen or [])
    hf = list(hard_to_fill or [])
    cl = list(closed or [])

    with session_scope() as s:
        matched = service.resolve_company(s, company)
        if not matched:
            console.error("ERR_COMPANY_NOT_FOUND", f"没有匹配 {company!r} 的公司。")
            raise typer.Exit(1)
        if len(matched) > 1:
            console.note(f"{company!r} 匹配 {len(matched)} 家，请用确切的 company_id：")
            for cc in matched[:10]:
                console.out(f"  {cc.id:22} {cc.name}")
            raise typer.Exit(1)
        target = matched[0]

        if show:
            rec = claim_for(target.id)
            console.out(f"公司：{target.name}（{target.id}）")
            console.out(f"  已认领：{'是' if target.verified else '否'}"
                        + (f" · {target.claimed_at:%Y-%m-%d}" if target.claimed_at else ""))
            console.out(f"  承诺回复：{target.response_sla_days or '未声明'}")
            if rec is None:
                console.note("claims.py 里没有这家的更正声明。")
                return
            live = service.search_jobs(s, company=target.id, limit=100)
            affected = [r for r in live if employer_correction(target.id, r["title"])]
            console.out(f"  日期口径：{rec.date_semantics or 'publish（默认）'}")
            for label, titles in (("常青岗", rec.evergreen_titles),
                                  ("难招岗", rec.hard_to_fill_titles),
                                  ("已停招", rec.closed_titles)):
                if titles:
                    console.out(f"  {label}：{', '.join(titles)}")
            console.ok(f"当前生效于 {len(affected)} / {len(live)} 个在架岗位（取前 100 条统计）")
            return

        if unverify:
            target.verified = False
            target.response_sla_days = None
            target.claimed_at = None
            console.ok(f"{target.name} 的数据库标记已撤销。")
            console.note("更正声明在 claims.py 里，要一并撤销请删掉那条 Claim 并提交。")
            return

        # Verify every declared title BEFORE recording anything.
        declared = ev + hf + cl
        if declared:
            pv = service.preview_claim_titles(s, target.id, declared)
            for raw, n in pv["matched"].items():
                console.out(f"  ✓ {raw}  命中 {n} 个在架岗位")
            if pv["unmatched"]:
                for raw in pv["unmatched"]:
                    console.out(f"  × {raw}  命中 0 个")
                    for cand in pv["did_you_mean"].get(raw, []):
                        console.out(f"      也许是：{cand}")
                console.error(
                    "ERR_TITLE_NO_MATCH",
                    "以上标题在该公司的在架岗位里一个都匹配不到。声明它等于什么都没做，"
                    "而雇主会以为我们照办了。请用上面的候选标题重试，或先跟雇主确认原文。",
                )
                raise typer.Exit(1)

        target.verified = True
        target.claimed_at = _dt.datetime.now(_dt.timezone.utc)
        if sla_days is not None:
            target.response_sla_days = sla_days
        console.ok(f"{target.name} 已在本地库标记为已认领。")
        console.note("排序与 ghost_score 均不受影响，它们是纯函数，认领买不到。")

        # claims.py is the durable record; the DB is rebuilt weekly and would lose this.
        today = _dt.date.today()
        lines = [
            "    Claim(",
            f'        company_id="{target.id}",',
            f"        claimed_on=dt.date({today.year}, {today.month}, {today.day}),",
            f'        note="{note or "<如何验证的>"}",',
        ]
        if sla_days is not None:
            lines.append(f"        response_sla_days={sla_days},")
        if req_dates:
            lines.append('        date_semantics="requisition_created",')
        for field_name, vals in (("evergreen_titles", ev), ("hard_to_fill_titles", hf),
                                 ("closed_titles", cl)):
            if vals:
                inner = ", ".join(f'"{v}"' for v in vals)
                lines.append(f"        {field_name}=({inner},),")
        lines.append("    ),")
        console.note("把下面这段加进 src/openhire/seed/claims.py 的 CLAIMS，否则下周重建就没了：")
        for ln in lines:
            console.out(ln)


# --- numbers (one source of truth for every public claim) ----------------------
@app.command(rich_help_panel=INDEX_PANEL)
def numbers(
    out: str = typer.Option("docs/numbers.json", "--out", help="Where to write the file."),
) -> None:
    """Export the figures our public writing is allowed to quote.

    Every article said "139 employers"; the companies table held 140, and two review rounds
    caught the mismatch. The numbers were being retyped from memory into each post, so they
    drifted the moment the index moved. This makes them derivable instead: one command, one
    file, and any claim that disagrees with it is wrong by definition.

    Each figure is named for exactly what it counts, because "139 vs 140" was never a wrong
    number — it was two different questions sharing one label.
    """
    import datetime as _dt
    import json as _json
    from pathlib import Path as _Path

    from sqlalchemy import func, select

    from .db import Job, session_scope
    from .db.models import Company

    console.cmd(f"ohp numbers --out {out}")
    today = _dt.datetime.now(_dt.timezone.utc)
    with session_scope() as s:
        # Live = not delisted and returned by the employer's system within 30 days of the
        # newest verification (service.live_clause, reports/101); every figure below uses it.
        cutoff = service.verified_cutoff(s)
        live_q = service.live_clause(cutoff)
        companies_total = s.execute(select(func.count()).select_from(Company)).scalar_one()
        employers_hiring = s.execute(
            select(func.count(func.distinct(Job.company_id))).where(live_q)
        ).scalar_one()
        live = s.execute(
            select(func.count()).select_from(Job).where(live_q)
        ).scalar_one()
        unverified = s.execute(
            select(func.count()).select_from(Job).where(Job.delisted_at.is_(None), Job.verified_at < cutoff)
        ).scalar_one() if cutoff is not None else 0
        posted = [
            (today - (p if p.tzinfo else p.replace(tzinfo=_dt.timezone.utc))).days
            for p in s.execute(
                select(Job.posted_at).where(live_q, Job.posted_at.isnot(None))
            ).scalars()
        ]
        # The most-quoted and most-fragile figure we publish: of the highest-scoring
        # postings, how many did the employer actually touch recently. It has moved 36 →
        # 67 → 75 → 67 in a week, and it was hardcoded in the README and the MCP docstring
        # both times, so it shipped stale twice. A number that moves every refresh belongs
        # here, where it is regenerated, and nowhere else.
        #
        # Denominator is ONLY the rows whose ATS reports a distinct last-touched time.
        # Ashby and Lever never do and Beisen does on 3% of rows; counting their silence
        # as "untouched" is what made the first version wrong by nearly 2x, in the
        # direction that made employers look worse.
        hi = list(s.execute(
            select(Job.posted_at, Job.updated_at).where(
                live_q, Job.ghost_score >= 0.99
            )
        ))
        hi_known = [
            (pa, up) for pa, up in hi
            if up is not None and pa is not None and up != pa
        ]
        hi_touched = sum(
            1 for _pa, up in hi_known
            if (today - (up if up.tzinfo else up.replace(tzinfo=_dt.timezone.utc))).days <= 30
        )
        thermometer = service.sector_thermometer(s)
        from collections import Counter as _Counter
        paid = _Counter(r[3] for r in service._salaried_rows(s))
        # Live postings a new graduate can apply for, by the same rule as search_jobs'
        # entry_level filter (the posting's own words, or an intern / junior title).
        new_grad = sum(
            1 for t, d in s.execute(select(Job.title, Job.description_raw).where(live_q))
            if service.is_entry_level(t, d)
        )
    posted.sort()
    n = len(posted) or 1

    def _pct(cut: int) -> float:
        return round(sum(1 for d in posted if d > cut) / n * 100, 1)

    data = {
        "generated_at": today.isoformat(),
        "companies_in_index": companies_total,
        "employers_with_live_postings": employers_hiring,
        "live_postings": live,
        "postings_unverified_over_30d": unverified,
        "postings_with_employer_posting_date": len(posted),
        "median_days_open": posted[n // 2] if posted else None,
        "pct_open_over_90d": _pct(90),
        "pct_open_over_180d": _pct(180),
        "pct_open_over_365d": _pct(365),
        "ghost_hi_postings": len(hi),
        "ghost_hi_with_last_touched_reported": len(hi_known),
        "pct_ghost_hi_touched_within_30d": (
            round(100 * hi_touched / len(hi_known)) if hi_known else None
        ),
        "live_postings_open_to_new_grads": new_grad,
        # Live postings whose employer published a pay range we would show, by currency
        # (salary_benchmark's population; most Chinese postings publish none).
        "live_postings_with_employer_published_pay": sum(paid.values()),
        "live_postings_with_employer_published_pay_by_currency": dict(paid.most_common()),
        # New postings by the employer's own posting date, per sector: the 30 days up to
        # window_end against the 30 days before. change_pct is null when the earlier window
        # is empty.
        "new_postings_by_sector_30d": thermometer,
    }
    path = _Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    console.ok(f"已写入 {path}")
    for k, v in data.items():
        if k == "new_postings_by_sector_30d" and v:
            console.out(f"  {k:38} 截至 {v['window_end']}")
            for sec, c in v["by_sector"].items():
                console.out(f"    {sec:36} 近 30 天 {c['last_30d']}，前 30 天 {c['prior_30d']}，变化 {c['change_pct']}%")
        elif k != "generated_at":
            console.out(f"  {k:38} {v}")
    console.note("对外文案只准引用这个文件里的数字。数字变了就重跑一次，不要凭记忆写。")


def main() -> None:  # console-script entry
    app()


if __name__ == "__main__":
    main()
