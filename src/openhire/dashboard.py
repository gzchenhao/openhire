"""求职看板 · the job-search dashboard (0.9.0, reports/161).

One page, built on the user's own machine from the index on that machine: the postings they
noted as applied (still up, taken down, or not seen for 30 days), and each standing watch
with what matches now, what appeared since they last asked, and what the employers published
in the last seven days. A file on disk: no server renders it, nothing is uploaded, and it
makes no request when opened.

Reading only. It does not advance a watch: `check_watches` is the pull that marks postings
as reported; this page peeks, so opening it never eats the "new since last check" list.
"""

from __future__ import annotations

import datetime as dt
import html

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import service
from .db import Application, Company, Job, Watch

REPO_URL = "https://github.com/gzchenhao/openhire"
RECENT_DAYS = 7
RECENT_SHOWN = 5

_FILTER_ZH = {"skills": "技能", "required_skills": "必须技能", "role_family": "岗位族", "location": "地点",
              "title": "岗位名含", "title_exclude": "岗位名不含", "seniority": "级别", "sector": "行业",
              "company": "公司", "remote": "远程", "entry_level": "收应届", "posted_within_days": "近几天发布",
              "min_salary": "最低薪资", "remote_scope": "远程范围", "board_url": "招聘页"}


def known_fingerprints(session: Session) -> list[str]:
    """Every fingerprint with a watch or a noted posting in this machine's index."""
    fps = set(session.execute(select(Watch.fingerprint).where(Watch.active.is_(True))).scalars())
    fps |= set(session.execute(select(Application.fingerprint)).scalars())
    return sorted(fps)


_VALUE_ZH = {"engineering": "工程", "data": "数据", "product": "产品", "design": "设计", "marketing": "市场", "sales": "销售",
             "hr": "人力", "ops": "运营", "autonomous_driving": "智驾", "embodied_ai": "具身", "ai_infra": "AI 基础设施",
             "finance": "金融", "semiconductors": "芯片", "battery": "动力电池", "aerospace": "航天与低空", "ic": "非管理岗", "management": "管理岗"}


def _filters_in_words(f: dict, lang: str) -> str:
    parts = []
    for k, v in f.items():
        if k.startswith("_") or k == "company_ids" or v in (None, "", [], False):
            continue
        vals = v if isinstance(v, list) else [v]
        if lang == "zh":
            vals = ["是" if x is True else _VALUE_ZH.get(x, x) if isinstance(x, str) else x for x in vals]
        val = ", ".join(str(x) for x in vals)
        parts.append(f"{_FILTER_ZH.get(k, k)}：{val}" if lang == "zh" else f"{k.replace('_', ' ')}: {val}")
    return ("；" if lang == "zh" else "; ").join(parts) or ("全部岗位" if lang == "zh" else "every posting")


def build(session: Session, fingerprint: str, now: dt.datetime | None = None) -> dict:
    """The dashboard's data: applications by status, and each watch peeked at, not pulled."""
    now = service._now(now)
    apps = service.check_applications(session, fingerprint, now=now)
    watches = []
    # "The last seven days" ends at the index's newest read, as hiring_trend does: on an index
    # refreshed last Monday, a window ending today would be mostly days nobody has read yet.
    newest = session.scalar(select(func.max(Job.verified_at)))
    if isinstance(newest, str):
        newest = dt.datetime.fromisoformat(newest)
    window_end = min(now, service._aware(newest)) if newest is not None else now
    week_ago = window_end - dt.timedelta(days=RECENT_DAYS)
    for w in session.execute(
        select(Watch).where(Watch.fingerprint == fingerprint, Watch.active.is_(True)).order_by(Watch.created_at)
    ).scalars():
        f = w.filters or {}
        shown = {k: v for k, v in f.items() if not k.startswith("_")}
        entry = {"watch_id": w.watch_id, "filters": shown,
                 "last_checked": service._aware(w.last_notified_at).date().isoformat() if w.last_notified_at else None}
        if f.get("board_url"):
            entry["board"] = True      # a live read; this page makes none
            watches.append(entry)
            continue

        args = (session, f.get("skills"), f.get("remote"), f.get("min_salary"))
        filters = dict(
            required_skills=f.get("required_skills"), role_family=f.get("role_family"),
            company_ids=f.get("company_ids"), location=f.get("location"), title=f.get("title"),
            seniority=f.get("seniority"), sector=f.get("sector"), entry_level=bool(f.get("entry_level")),
            posted_within_days=f.get("posted_within_days"), title_exclude=f.get("title_exclude"),
            remote_scope=f.get("remote_scope"))

        # One pass over what the watch matches: a count, and the week's postings as the few
        # fields a row shows. Nothing else of the matching set is kept (a broad watch matches
        # thousands of postings, each with a description this page never shows).
        matching, recent = 0, []
        for j, score in service._scan_matches(*args, None, now, **filters):
            matching += 1
            if j.posted_at is not None and service._aware(j.posted_at) >= week_ago:
                recent.append((score, service._aware(j.posted_at), {
                    "job_id": j.id, "title": j.title, "company_id": j.company_id, "location": j.location,
                    "posted": service._aware(j.posted_at).date().isoformat()}, j.seq))
        since = service._aware(w.last_notified_at)
        entry["matching_now"] = matching
        entry["new_since_last_check"] = (
            service._count_matches(*args, since, now, **filters)[0] if since is not None else None)
        # Newest first; postings of the same moment in the order a search ranks them (by
        # score, and equal scores in the order the table holds them).
        recent.sort(key=lambda t: t[3])
        recent.sort(key=lambda t: t[0], reverse=True)
        recent.sort(key=lambda t: t[1], reverse=True)
        entry["published_last_7d"] = len(recent)
        rows = []
        for _, _, row, _ in recent[:RECENT_SHOWN]:
            c = session.get(Company, row["company_id"])
            # The link is not among the columns a scan reads: fetched for the few rows shown.
            link = session.scalar(select(Job.apply_channel).where(Job.id == row["job_id"]))
            rows.append({"job_id": row["job_id"], "title": row["title"], "company": c.name if c else row["company_id"],
                         "location": row["location"], "posted": row["posted"],
                         "apply_channel": link})
        entry["recent"] = rows
        watches.append(entry)
    return {"fingerprint": fingerprint, "generated_on": now.date().isoformat(),
            "index_read_on": window_end.date().isoformat(),
            "applications": apps, "watches": watches}


_CSS = """:root{--bg:#f6f6f0;--bg2:#fff;--fg:#1a1a1a;--dim:#777;--accent:#c0392b;--link:#1a6496;--border:#e0e0d8;--ok:#2e7d4f;--warn:#b9770e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font-family:"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-size:15px;line-height:1.7}
main{max-width:900px;margin:0 auto;padding:36px 24px 48px}
.kicker{font-size:11px;letter-spacing:.15em;color:var(--dim);margin:0 0 10px}
h1{font-size:24px;line-height:1.3;margin:0 0 6px}
.sub{font-size:13px;color:var(--dim);margin:0 0 22px;padding-bottom:18px;border-bottom:1px solid var(--border)}
.strip{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:0 0 20px}
.tile{background:var(--bg2);border:1px solid var(--border);border-radius:6px;padding:12px 14px}
.tile p{margin:0}.tile .k{font-size:11px;color:var(--dim);letter-spacing:.08em}.tile .v{font-size:22px;font-weight:700;line-height:1.4}
.tile .v.open{color:var(--ok)}.tile .v.closed{color:var(--accent)}.tile .v.not_verified_recently{color:var(--warn)}
h2{font-size:15px;font-weight:700;margin:30px 0 12px}
h2 span{font-size:11px;color:var(--accent);letter-spacing:.1em;margin-right:10px}
.row,.watch{background:var(--bg2);border:1px solid var(--border);border-radius:6px;padding:12px 16px;margin:0 0 8px}
.row{display:grid;grid-template-columns:86px 1fr;gap:4px 14px;align-items:start}
.badge{font-size:12px;font-weight:700;border:1px solid currentColor;border-radius:12px;padding:1px 10px;text-align:center;align-self:start;margin-top:3px}
.badge.open{color:var(--ok)}.badge.closed{color:var(--accent)}.badge.not_verified_recently{color:var(--warn)}
.t{font-weight:700}.m{font-size:13px;color:var(--dim)}.w{font-size:13px}
.watch .f{font-size:13px;font-weight:700;color:var(--accent);border-left:3px solid var(--accent);padding-left:10px;margin:0 0 6px}
.watch ul{list-style:none;margin:8px 0 0;padding:0}.watch li{font-size:14px;padding:6px 0;border-top:1px solid var(--border)}
.empty{font-size:14px;color:var(--dim);background:var(--bg2);border:1px dashed var(--border);border-radius:6px;padding:14px 16px}
a{color:var(--link);text-decoration:none;overflow-wrap:anywhere}
footer{font-size:12px;color:var(--dim);margin-top:26px;line-height:1.8}
@media (max-width:640px){.strip{grid-template-columns:repeat(2,1fr)}.row{grid-template-columns:1fr}}
@media print{body{background:#fff}.row,.watch{break-inside:avoid}}"""

_BADGE = {"open": {"zh": "在架", "en": "live"}, "closed": {"zh": "已下架", "en": "closed"},
          "not_verified_recently": {"zh": "说不准", "en": "unseen 30d"}}


def render_html(data: dict, lang: str = "zh") -> str:
    """A self-contained page: no script, no external request, readable on a phone, printable."""
    zh = lang == "zh"
    e = html.escape
    apps = data["applications"]
    counts = apps["counts"]
    out = [f'<p class="kicker">{"求职看板" if zh else "JOB-SEARCH DASHBOARD"} · {data["generated_on"]}</p>',
           f'<h1>{"我的求职看板" if zh else "My job search"}</h1>',
           '<p class="sub">%s</p>' % e(apps["summary"][lang])]
    tiles = [("记下的岗位" if zh else "Noted", counts["total"], ""), ("还在架" if zh else "Still live", counts["open"], "open"),
             ("已下架" if zh else "Closed", counts["closed"], "closed"),
             ("30 天没出现" if zh else "Unseen 30 days", counts["not_verified_recently"], "not_verified_recently")]
    out.append('<div class="strip">' + "".join(
        f'<div class="tile"><p class="k">{e(k)}</p><p class="v {c}">{v}</p></div>' for k, v, c in tiles) + "</div>")

    out.append(f'<h2><span>01</span>{"我投的岗位" if zh else "Postings I applied to"}</h2>')
    if not apps["applications"]:
        out.append('<p class="empty">%s</p>' % e(
            "还没有记下任何岗位。投了之后对助手说「我投了这几个」，它会记下岗位编号，这里就会出现。" if zh else
            "Nothing noted yet. After applying, tell your assistant which postings you applied to; they will show up here."))
    for a in apps["applications"]:
        where = " · ".join(x for x in (a["company"], a.get("location") or "") if x)
        noted = (f"{a['noted_at']} 记下，第 {a['days_since_noted']} 天" if zh else f"noted {a['noted_at']}, day {a['days_since_noted']}") \
            if a.get("noted_at") else ""
        link = f' · <a href="{e(a["apply_channel"], quote=True)}">{"雇主页面" if zh else "employer page"}</a>' if a.get("apply_channel") else ""
        out.append(
            f'<div class="row"><span class="badge {a["status"]}">{_BADGE[a["status"]][lang]}</span><div>'
            f'<div class="t">{e(a["title"])}</div><div class="m">{e(where)} · {e(noted)}{link}</div>'
            f'<div class="w">{e(a["status_in_words"][lang])}</div></div></div>')

    out.append(f'<h2><span>02</span>{"我的盯岗" if zh else "My watches"}</h2>')
    if not data["watches"]:
        out.append('<p class="empty">%s</p>' % e(
            "还没有盯岗。对助手说「帮我盯上海的感知算法岗」，之后这里会列出每周新发的岗位。" if zh else
            "No watch yet. Ask your assistant to watch a kind of role; new postings will be listed here each week."))
    for w in data["watches"]:
        block = [f'<p class="f">{e(_filters_in_words(w["filters"], lang))}</p>']
        if w.get("board"):
            block.append('<div class="w">%s</div>' % e(
                "这是盯一个招聘页的盯岗，要现读雇主页面，看板不联网；问助手「检查一下」。" if zh else
                "This watch reads an employer's board live; the dashboard makes no request. Ask your assistant to check."))
        else:
            bits = [f"现在匹配 {w['matching_now']} 条" if zh else f"{w['matching_now']} match now"]
            if w.get("new_since_last_check") is not None:
                bits.append(f"上次检查（{w['last_checked']}）之后新出现 {w['new_since_last_check']} 条" if zh
                            else f"{w['new_since_last_check']} appeared since the last check ({w['last_checked']})")
            else:
                bits.append("还没检查过，第一次检查列出的是已有岗位" if zh else "not checked yet; the first check lists postings already live")
            bits.append(f"截至 {data['index_read_on']} 的 {RECENT_DAYS} 天里雇主新发 {w['published_last_7d']} 条" if zh
                        else f"{w['published_last_7d']} published by employers in the {RECENT_DAYS} days to {data['index_read_on']}")
            block.append('<div class="w">%s</div>' % e(("；" if zh else "; ").join(bits) + ("。" if zh else ".")))
            if w["recent"]:
                items = "".join(
                    f'<li><span class="t">{e(r["title"])}</span> <span class="m">{e(" · ".join(x for x in (r["company"], r.get("location") or "", r["posted"]) if x))}</span>'
                    + (f' · <a href="{e(r["apply_channel"], quote=True)}">{"雇主页面" if zh else "employer page"}</a>' if r.get("apply_channel") else "")
                    + "</li>" for r in w["recent"])
                block.append(f"<ul>{items}</ul>")
        out.append('<div class="watch">' + "".join(block) + "</div>")

    foot = [("这一页在你自己的电脑上生成，没有上传到任何地方，打开时也不联网。" if zh
             else "This page was built on your own machine, uploaded nowhere, and makes no request when opened."),
            ("只说岗位在不在，不说雇主看没看：谁也看不到雇主的收件箱。" if zh
             else "It says whether a posting is still up, never whether the employer read you: nobody can see an employer's inbox."),
            ("数据来自雇主自己的招聘系统，由 OpenHire 读取；索引与代码公开：" if zh
             else "Data from employers' own hiring systems as read by OpenHire; the index and code are public: ")
            + f'<a href="{REPO_URL}">{REPO_URL}</a>']
    title = "求职看板" if zh else "Job-search dashboard"
    return ("<!doctype html>\n<html lang=\"%s\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>%s</title><style>%s</style></head><body><main>%s<footer>%s</footer></main></body></html>\n"
            % ("zh-CN" if zh else "en", title, _CSS, "".join(out), "<br>".join(foot)))
