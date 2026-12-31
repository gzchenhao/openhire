"""岗位体检单 · the posting check (0.9.0, reports/161).

One posting, everything this index has measured about it, in one fixed shape: is it still
there, how long has it been up (against the same employer's other postings), what the
employer published and took down in the last 30 days, the pay the employer states beside
what comparable postings state, what the posting requires, what to confirm before applying,
and what no index can see. The same facts search_jobs, get_job, get_company_info and
salary_benchmark already return, gathered so an assistant makes one call and prints one card
instead of composing (and embroidering) four.

Read-only, no network, nothing about the user. Never a score and never a verdict: every
line is a measured fact with its date, or the plain statement that it was not measured.
"""

from __future__ import annotations

import datetime as dt
import html

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import service
from .db import Company, Job

REPO_URL = "https://github.com/gzchenhao/openhire"

# What no index can know. Printed on every card so a long time open, or a live status, is
# not read as more than it is.
NOT_MEASURABLE = (
    {"zh": "雇主有没有看到你的投递、多久回复：谁也看不到雇主的收件箱。",
     "en": "Whether the employer has seen your application, or how fast it replies: nobody can see an employer's inbox."},
    {"zh": "这个岗位是否还有名额：只能看到启事还在不在。",
     "en": "Whether the role still has headcount: only whether the posting is still up."},
    {"zh": "启事挂得久的原因：长期储备、难招、还是没及时撤下，从外面看是一样的。",
     "en": "Why a posting has been up for long: a standing talent pool, a hard-to-fill role and one nobody took down look the same from outside."},
)

_LEVEL_ZH = {"intern": "实习", "junior": "初级", "senior": "高级", "staff": "资深专家", "lead": "负责人",
             "manager": "经理", "director": "总监"}
_FAMILY_ZH = {"engineering": "工程", "data": "数据", "product": "产品", "design": "设计", "marketing": "市场",
              "sales": "销售", "hr": "人力", "ops": "运营", "other": "其他"}
_SECTOR_ZH = {"autonomous_driving": "智驾", "embodied_ai": "具身", "ai_infra": "AI 基础设施", "finance": "金融",
              "semiconductors": "芯片", "battery": "动力电池", "aerospace": "航天与低空", "other": "其他"}
_DEGREE_ZH = {"associate": "大专", "bachelor": "本科", "master": "硕士", "phd": "博士"}
_TRACK_ZH = {"campus": "校招", "intern": "实习", "experienced": "社招"}
_STATUS = {
    "live": {"zh": "在架", "en": "live"},
    "closed": {"zh": "已下架", "en": "closed"},
    "not_verified_recently": {"zh": "说不准", "en": "not seen for 30 days"},
}


def _status_label(check: dict, lang: str) -> str:
    """The status, dated when it is not today's: "live as of 2026-12-21", never a bare "live"
    beside the date of the check."""
    day = (check["dates"].get("verified_at") or "")[:10]
    if check["status"] != "live" or not day or day >= check["checked_on"]:
        return _STATUS[check["status"]][lang]
    return f"截至 {day} 在架" if lang == "zh" else f"live as of {day}"


def _money(n: int | None) -> str:
    return f"{n:,}" if n is not None else "?"


def _peers(session: Session, currency: str, family: str | None, level: str | None, sector: str | None) -> dict:
    """Comparable postings with employer-published pay, narrowest group that has enough of
    them: family + level + sector, then family + level, then family. Empty when the role
    family is unknown."""
    level = level if level and level != "unknown" else None
    tries: list[dict] = []
    if family and level and sector:
        tries.append({"role_family": family, "seniority": [level], "sector": sector})
    if family and level:
        tries.append({"role_family": family, "seniority": [level]})
    if family:
        tries.append({"role_family": family})
    # No family, no group: "every posting paid in USD" is not a comparison.
    bench: dict = {}
    for f in tries:
        bench = service.salary_benchmark(session, currency=currency, **f)
        if bench.get("annual_low") and bench.get("annual_high"):
            break
    return bench


def _group_words(applied: dict) -> dict:
    zh, en = [], []
    if applied.get("role_family"):
        zh.append(_FAMILY_ZH.get(applied["role_family"], applied["role_family"]) + "类")
        en.append(applied["role_family"])
    if applied.get("seniority"):
        lv = applied["seniority"][0]
        zh.append(_LEVEL_ZH.get(lv, lv))
        en.append(lv)
    if applied.get("sector"):
        zh.append(_SECTOR_ZH.get(applied["sector"], applied["sector"]) + "行业")
        en.append(applied["sector"].replace("_", " "))
    cur = applied.get("currency", "")
    return {"zh": ("、".join(zh) + "，" if zh else "") + f"以 {cur} 标薪", "en": (", ".join(en) + ", " if en else "") + f"paid in {cur}"}


def check_posting(session: Session, job_id: str, now: dt.datetime | None = None) -> dict:
    """Everything measured about one posting, as facts plus a ready-to-print card (zh, en)."""
    now = service._now(now)
    row = service.get_job(session, job_id, now=now, max_chars=1)      # refuses an unknown id
    job = session.get(Job, row["job_id"])
    company = session.get(Company, job.company_id)
    info = service.get_company_info(session, job.company_id, now=now)
    status = row["status"]

    # How this posting's time on the shelf sits among the same employer's live postings.
    cutoff = service.verified_cutoff(session)
    days = sorted(
        int(d) for (d,) in session.execute(
            select(func.julianday(now) - func.julianday(func.coalesce(Job.posted_at, Job.first_seen_at)))
            .where(Job.company_id == job.company_id, service.live_clause(cutoff))
        ) if d is not None
    )
    mine = row.get("days_open")
    among = None
    if days and mine is not None and status == "live" and len(days) >= 5:
        shorter = sum(1 for d in days if d < mine)
        among = {"live_postings": len(days), "median_days_open": days[len(days) // 2],
                 "open_longer_than_pct": round(100 * shorter / len(days))}

    # The same role listed in other cities (same role_group), so the seeker sees the choice.
    group = row.get("role_group")
    siblings = []
    if group:
        for jid, title, loc in session.execute(
            select(Job.id, Job.title, Job.location)
            .where(Job.company_id == job.company_id, service.live_clause(cutoff))
            # The first ten in the order the table holds them, as before these rows were
            # found through an index (which hands them back in its own order).
            .order_by(service._storage_order(session))
        ):
            if jid != job.id and service.role_group(job.company_id, title) == group:
                siblings.append({"job_id": jid, "location": loc})
    siblings = siblings[:10]

    # Pay as the employer states it, beside what comparable live postings state.
    lo, hi, cur = row.get("salary_min"), row.get("salary_max"), row.get("salary_currency")
    period = row.get("salary_period")
    pay: dict = {"stated": bool(lo or hi)}
    if pay["stated"] and cur:
        pay.update({"low": lo, "high": hi, "currency": cur.upper(), "period": period,
                    "annual_low": service.annualise(lo, period), "annual_high": service.annualise(hi, period)})
        # The same family the benchmark gives an unclassified row: the stored one, else the title rule.
        family = row.get("role_family") or (service.classify_role_family_heuristic(row["title"] or "") or "").lower() or None
        bench = _peers(session, cur.upper(), family, row.get("seniority"), row.get("sector"))
        if bench:
            pay["peers"] = {
                "postings": bench.get("postings", 0), "employers": bench.get("employers", 0),
                "group": bench.get("filters_applied", {}), "annual_low": bench.get("annual_low"),
                "annual_high": bench.get("annual_high"),
            }
    elif pay["stated"]:
        # Numbers with no currency on the row: say so, and compare with nothing.
        pay.update({"low": lo, "high": hi, "currency": None, "period": period})
    elif row.get("salary_raw"):
        pay["raw"] = row["salary_raw"]

    trend = info.get("hiring_trend") or {}
    out = {
        "@type": "PostingCheck",
        "job_id": row["job_id"], "title": row["title"], "company": row["company"],
        "company_id": row["company_id"], "location": row.get("location"), "sector": row.get("sector"),
        "checked_on": now.date().isoformat(),
        "status": status,
        **({"status_in_words": row["status_in_words"]} if row.get("status_in_words") else {}),
        "dates": {
            "date_source": row.get("date_source"), "datePosted": row.get("datePosted"),
            "days_open": mine, "verified_at": row.get("verified_at"),
            "relist_count": int(job.relist_count or 0),
            "updated_at": row.get("updated_at"), "days_since_update": row.get("days_since_update"),
            "in_words": row.get("dates_in_words"),
        },
        "among_this_employers_postings": among,
        "same_role_other_locations": siblings,
        "employer": {
            "active_jobs": info.get("active_jobs"), "median_days_open": info.get("median_days_open"),
            "posting_dates_reported": info.get("posting_dates_reported"),
            "claimed": info.get("claimed"), "response_sla_days": row.get("response_sla_days"),
            "hiring_trend": trend,
            **({"also_posts_on": info["also_posts_on"]} if info.get("also_posts_on") else {}),
        },
        "pay": pay,
        "seniority": row.get("seniority"), "seniority_basis": row.get("seniority_basis"),
        **({"seniority_quote": row["seniority_quote"]} if row.get("seniority_quote") else {}),
        "requirements": row.get("requirements"),
        **({"text_not_kept": row["text_not_kept"]} if row.get("text_not_kept") else {}),
        "remote_policy": row.get("remote_policy"),
        "check_before_apply": row.get("check_before_apply") or [],
        **({"employer_correction": row["employer_correction"]} if row.get("employer_correction") else {}),
        "apply_channel": row.get("apply_channel"),
        **({"apply_channel_note": row["apply_channel_note"]} if row.get("apply_channel_note") else {}),
        "not_measurable": list(NOT_MEASURABLE),
        "next_steps": {
            "zh": "域名、备案、工商登记这些公司层面的查证，用 check_employer 带上这个 job_id；投了之后用 check_applications 记下，之后随时问它还在不在。",
            "en": "For company-level checks (domain age, ICP record, company register) run check_employer with this job_id; after applying, record it with check_applications and ask any time whether it is still up.",
        },
        "source": {
            "zh": f"事实来自雇主自己的招聘系统，由 OpenHire 读取；索引与代码公开：{REPO_URL}",
            "en": f"Facts from the employer's own hiring system as read by OpenHire; the index and code are public: {REPO_URL}",
        },
        "not_a_verdict": "这是一张量到了什么的清单，不是该不该投的结论。 A list of what was measured, not advice to apply or not.",
    }
    out["card"] = {"zh": render_markdown(out, "zh"), "en": render_markdown(out, "en")}
    return out


# --- rendering ------------------------------------------------------------------------------

def _lines(check: dict, lang: str) -> list[tuple[str, list[str]]]:
    """The seven fixed sections as (heading, lines). One source for Markdown and HTML."""
    zh = lang == "zh"
    d, emp, pay = check["dates"], check["employer"], check["pay"]
    st = check["status"]
    sec: list[tuple[str, list[str]]] = []

    # 1 still there?
    label = _status_label(check, lang)
    s1 = ["**" + (label if zh else label[0].upper() + label[1:]) + "**"]
    if check.get("status_in_words"):
        s1.append(check["status_in_words"][lang])
    sec.append(("还在不在" if zh else "Is it still there", s1))

    # 2 how long
    s2 = [(d.get("in_words") or {}).get(lang) or ("没有日期信息。" if zh else "No date information.")]
    a = check.get("among_this_employers_postings")
    if a:
        s2.append(
            f"这家公司在架 {a['live_postings']} 条，发布日期距今的天数中位 {a['median_days_open']} 天；这一条比其中 {a['open_longer_than_pct']}% 的岗位发布得早。"
            if zh else
            f"This employer has {a['live_postings']} live postings, median {a['median_days_open']} days since posting; this one was posted earlier than {a['open_longer_than_pct']}% of them.")
    if d.get("relist_count"):
        s2.append(f"雇主重新发布过 {d['relist_count']} 次。" if zh else f"The employer has republished it {d['relist_count']} time(s).")
    if check.get("employer_correction"):
        note = check["employer_correction"].get("note") if isinstance(check["employer_correction"], dict) else None
        if note:
            s2.append(("雇主说明：" if zh else "The employer says: ") + str(note))
    sibs = check.get("same_role_other_locations") or []
    if sibs:
        here = (check.get("location") or "").strip()
        elsewhere = sorted({(s.get("location") or "").strip() for s in sibs} - {here, ""})
        if elsewhere:
            locs = ("、" if zh else "; ").join(elsewhere[:6])
            s2.append(f"同一岗位还挂在这些地点：{locs}。" if zh else f"The same role is also listed in: {locs}.")
        else:
            s2.append(f"同名岗位在同一地点还有 {len(sibs)} 条，编号不同。" if zh
                      else f"{len(sibs)} more posting(s) with the same title in the same place, under different ids.")
    sec.append(("挂了多久" if zh else "How long has it been up", s2))

    # 3 employer's last 30 days
    tr = emp.get("hiring_trend") or {}
    s3 = [(tr.get("in_words") or {}).get(lang) or ("没有这家雇主近 60 天的数。" if zh else "No 60-day counts for this employer.")]
    if emp.get("also_posts_on"):
        s3.append("这家公司还有岗位发在本工具读不到的门户上，上面的数不含那些。" if zh
                  else "This employer also posts on a portal this index cannot read; the counts above leave those out.")
    sec.append(("这家公司近 30 天" if zh else "This employer, last 30 days", s3))

    # 4 pay
    s4 = []
    if pay.get("stated") and not pay.get("currency"):
        s4.append(f"雇主系统里的数字是 {_money(pay.get('low'))} 到 {_money(pay.get('high'))}，没有写币种，问招聘方。" if zh
                  else f"The employer's system carries {_money(pay.get('low'))} to {_money(pay.get('high'))} with no currency; ask the recruiter.")
    elif pay.get("stated"):
        per = {"monthly": ("月薪", "per month"), "annual": ("年薪", "per year")}.get(pay.get("period") or "annual", ("", ""))
        s4.append(f"雇主标的{per[0]}：{_money(pay.get('low'))} 到 {_money(pay.get('high'))} {pay['currency']}。" if zh
                  else f"The employer states {_money(pay.get('low'))} to {_money(pay.get('high'))} {pay['currency']} {per[1]}.")
        p = pay.get("peers")
        g = _group_words((p or {}).get("group") or {"currency": pay["currency"]})
        if p is None:
            s4.append("这个岗位没有归到岗位族，不给同类参照。" if zh else "This posting has no role family on record, so no comparison group.")
        elif p.get("annual_low") and p.get("annual_high"):
            s4.append(
                f"同类参照（{g['zh']}，{p['postings']} 条、{p['employers']} 家）：年薪下限中位 {_money(p['annual_low']['median'])}，上限中位 {_money(p['annual_high']['median'])}；"
                f"这一条折成年薪是 {_money(pay.get('annual_low'))} 到 {_money(pay.get('annual_high'))}。雇主公开标注，不是成交价。"
                if zh else
                f"Comparable postings ({g['en']}; {p['postings']} postings, {p['employers']} employers): median low end {_money(p['annual_low']['median'])}, median high end {_money(p['annual_high']['median'])} a year; "
                f"this one is {_money(pay.get('annual_low'))} to {_money(pay.get('annual_high'))} a year. Published ranges, not offers.")
        else:
            s4.append(f"同类里标了薪资的只有 {p.get('postings', 0)} 条，不足 {service.MIN_PEERS} 条，不给分位。" if zh
                      else f"Only {p.get('postings', 0)} comparable postings state pay, under {service.MIN_PEERS}, so no quantiles.")
    elif pay.get("raw"):
        r = pay["raw"]
        s4.append(f"雇主系统里的数字是 {r.get('min')} 到 {r.get('max')} {r.get('currency') or ''}，读不出是时薪、月薪还是年薪，问招聘方。" if zh
                  else f"The employer's system carries {r.get('min')} to {r.get('max')} {r.get('currency') or ''}; the period is unclear, so ask the recruiter.")
    else:
        s4.append("雇主没有写薪资。" if zh else "The employer states no pay.")
    sec.append(("薪资" if zh else "Pay", s4))

    # 5 requirements
    req = check.get("requirements") or {}
    s5 = []
    deg, yrs, track = req.get("min_degree"), req.get("min_years"), req.get("hire_track")
    if check.get("text_not_kept"):
        # A closed posting whose text the public index no longer carries: "not stated" would
        # be a claim about a text nobody here has read.
        s5.append(check["text_not_kept"][lang])
    elif zh:
        s5.append("最低学历：" + (_DEGREE_ZH.get(deg, deg) if deg else "启事没写"))
        s5.append("最少年限：" + (f"{yrs} 年" if yrs is not None else "启事没写"))
        if track:
            s5.append("招聘类型：" + _TRACK_ZH.get(track, track))
    else:
        s5.append("Lowest required degree: " + (deg or "not stated"))
        s5.append("Fewest years asked: " + (str(yrs) if yrs is not None else "not stated"))
        if track:
            s5.append("Hiring track: " + track)
    visa, quote = req.get("visa_sponsorship"), req.get("visa_quote")
    in_six = any((c.get("code") or "").startswith("visa_sponsorship") for c in check.get("check_before_apply") or [])
    if visa and quote and not in_six:      # section 6 quotes it with what to ask; say it once
        s5.append(("签证原话：" if zh else "On visas, the posting says: ") + f"“{quote}”")
    lv = check.get("seniority")
    if lv and lv != "unknown":
        basis = check.get("seniority_basis")
        s5.append((f"级别：{_LEVEL_ZH.get(lv, lv)}（依据：{'岗位名' if basis == 'title' else '启事正文'}）" if zh
                   else f"Level: {lv} (from the {'title' if basis == 'title' else 'description'})"))
    sec.append(("要求" if zh else "What it asks for", s5))

    # 6 confirm before applying
    # "no salary stated" is already section 4; everything else is carried over as it is.
    s6 = [c[lang] for c in check.get("check_before_apply") or [] if c.get(lang) and c.get("code") != "salary_not_stated"]
    if not s6:
        s6 = ["量到的事实里没有需要特别确认的。" if zh else "Nothing in the measured facts needs a special check."]
    sec.append(("投之前要确认" if zh else "Confirm before you apply", s6))

    # 7 what nobody can see
    sec.append(("我们看不到的" if zh else "What nobody can see", [m[lang] for m in check["not_measurable"]]))
    return sec


def render_markdown(check: dict, lang: str = "zh") -> str:
    zh = lang == "zh"
    head = ("## 岗位体检单 · " if zh else "## Posting check · ") + check["title"]
    sub = " · ".join(x for x in (check["company"], check.get("location")) if x)
    sub += (f" · 体检日期 {check['checked_on']}" if zh else f" · checked {check['checked_on']}")
    out = [head, sub, ""]
    for i, (title, lines) in enumerate(_lines(check, lang), 1):
        out.append(f"**{i}. {title}**")
        out.extend(f"- {ln}" for ln in lines)
        out.append("")
    if check.get("apply_channel"):
        out.append(("投递链接（雇主自己的页面）：" if zh else "Apply link (the employer's own page): ") + check["apply_channel"])
    elif check.get("apply_channel_note"):
        out.append(("投递链接：雇主系统给的链接不在我们认识的域名上，没有给出，请从公司官网进入。" if zh
                    else "Apply link: withheld, the employer's system returned a host this index does not recognise; go through the company's own site."))
    out.append(check["source"][lang])
    out.append("只列量到的事实，不下结论。" if zh else "Measured facts only; no verdict.")
    return "\n".join(out)


_CARD_CSS = """:root{--bg:#f6f6f0;--bg2:#fff;--fg:#1a1a1a;--dim:#777;--accent:#c0392b;--link:#1a6496;--border:#e0e0d8;--ok:#2e7d4f;--warn:#b9770e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font-family:"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-size:15px;line-height:1.7}
main{max-width:760px;margin:0 auto;padding:36px 24px 48px}
.kicker{font-size:11px;letter-spacing:.15em;color:var(--dim);margin:0 0 10px}
h1{font-size:24px;line-height:1.3;margin:0 0 6px}
.sub{font-size:13px;color:var(--dim);margin:0 0 22px;padding-bottom:18px;border-bottom:1px solid var(--border)}
.strip{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:0 0 14px}
.tile{background:var(--bg2);border:1px solid var(--border);border-radius:6px;padding:12px 14px}
.tile p{margin:0}.tile .k{font-size:11px;color:var(--dim);letter-spacing:.08em}.tile .v{font-size:17px;font-weight:700;line-height:1.5}.tile .v.live{color:var(--ok)}.tile .v.closed{color:var(--accent)}.tile .v.not_verified_recently{color:var(--warn)}.tile .n{font-size:11px;color:var(--dim)}
@media (max-width:640px){.strip{grid-template-columns:repeat(2,1fr)}}
section{background:var(--bg2);border:1px solid var(--border);border-radius:6px;padding:12px 18px;margin:0 0 10px}
h2{font-size:13px;font-weight:700;color:var(--accent);margin:0 0 6px}
h2 span{font-size:11px;letter-spacing:.1em;margin-right:8px}
ul{list-style:none;margin:0;padding:0}li{font-size:14px;padding:3px 0}
a{color:var(--link);text-decoration:none;overflow-wrap:anywhere}
footer{font-size:12px;color:var(--dim);margin-top:18px;line-height:1.8}
@media print{body{background:#fff}section{break-inside:avoid}}"""


def _strip(check: dict, lang: str) -> str:
    """Four facts as tiles: status, days up, the employer's last 30 days, stated pay."""
    zh = lang == "zh"
    d, pay = check["dates"], check["pay"]
    tr = (check["employer"].get("hiring_trend") or {})
    floor = d.get("date_source") == "index_first_seen"
    tiles = [
        ("状态" if zh else "Status", _STATUS[check["status"]][lang],
         "" if _status_label(check, lang) == _STATUS[check["status"]][lang]
         else (f"截至 {d['verified_at'][:10]}" if zh else f"as of {d['verified_at'][:10]}")),
        ("距发布" if zh else "Since posting",
         (("至少 " if zh else "at least ") if floor else "") + (f"{d['days_open']} 天" if zh else f"{d['days_open']} days") if d.get("days_open") is not None else "?",
         ("从首次发现算起" if zh else "since first seen") if floor else ("按雇主发布日期算" if zh else "from the employer's own date")),
        ("公司近 30 天" if zh else "Employer, 30 days",
         (f"新发 {tr['new_last_30d']} · 下架 {tr['delisted_last_30d']}" if zh else f"{tr['new_last_30d']} new · {tr['delisted_last_30d']} closed") if tr else "?",
         ("雇主系统里的数" if zh else "from its own system")),
        ("雇主标的薪资" if zh else "Stated pay",
         (f"{_money(pay.get('low'))} – {_money(pay.get('high'))}" if pay.get("stated") else ("没写" if zh else "none")),
         ((pay.get("currency") or ("没写币种" if zh else "no currency")) + {"monthly": " 月薪" if zh else " / month", "annual": " 年薪" if zh else " / year"}.get(pay.get("period") or "annual", "")) if pay.get("stated") else ""),
    ]
    cells = "".join(
        f'<div class="tile"><p class="k">{html.escape(k)}</p><p class="v{" " + check["status"] if i == 0 else ""}">{html.escape(v)}</p>'
        f'<p class="n">{html.escape(n)}</p></div>' for i, (k, v, n) in enumerate(tiles))
    return f'<div class="strip">{cells}</div>'


def _md_inline(text: str) -> str:
    """Escape, then turn the card's own **bold** into <b>. Nothing else is interpreted."""
    t = html.escape(text)
    parts = t.split("**")
    if len(parts) % 2 == 1:
        t = "".join(p if i % 2 == 0 else f"<b>{p}</b>" for i, p in enumerate(parts))
    return t


def render_html(check: dict, lang: str = "zh") -> str:
    """A self-contained page for one check: no script, no external request, prints to one sheet."""
    zh = lang == "zh"
    title = ("岗位体检单 · " if zh else "Posting check · ") + check["title"]
    sub = " · ".join(html.escape(x) for x in (check["company"], check.get("location") or "") if x)
    body = [f'<p class="kicker">{"岗位体检单" if zh else "POSTING CHECK"} · {check["checked_on"]}</p>',
            f"<h1>{html.escape(check['title'])}</h1>",
            f'<p class="sub">{sub}</p>']
    body.append(_strip(check, lang))
    for i, (head, lines) in enumerate(_lines(check, lang), 1):
        items = "".join(f"<li>{_md_inline(ln)}</li>" for ln in lines)
        body.append(f"<section><h2><span>{i:02d}</span>{html.escape(head)}</h2><ul>{items}</ul></section>")
    foot = []
    if check.get("apply_channel"):
        u = html.escape(check["apply_channel"], quote=True)
        foot.append(("投递链接（雇主自己的页面）：" if zh else "Apply link (the employer's own page): ") + f'<a href="{u}">{u}</a>')
    foot.append(html.escape(check["source"][lang]).replace(REPO_URL, f'<a href="{REPO_URL}">{REPO_URL}</a>'))
    foot.append("只列量到的事实，不下结论。" if zh else "Measured facts only; no verdict.")
    return ("<!doctype html>\n<html lang=\"%s\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>%s</title><style>%s</style></head><body><main>%s<footer>%s</footer></main></body></html>\n"
            % ("zh-CN" if zh else "en", html.escape(title), _CARD_CSS, "".join(body), "<br>".join(foot)))
