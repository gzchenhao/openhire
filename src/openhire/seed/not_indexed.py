"""Known-but-not-indexed employers: "not in the index, and here is why".

The index covers employers whose public ATS answers a plain GET or POST with the postings
in the clear (Greenhouse, Lever, Ashby, Beisen, Moka). A group of the hottest Chinese
employers in our target industry run their careers sites on Feishu Recruitment (飞书招聘),
whose job-list API requires a client-computed request signature (`_signature`) and loads a
captcha SDK. reports/014 and reports/020 settled the rule: a request signature is access
control, not a transport encoding, and we do not work around it. So those employers are
absent from the index on purpose, and this file says so.

Without this registry a job seeker asking for Momenta got the same generic "not indexed"
hint as a typo, and get_company_info returned ERR_COMPANY_NOT_FOUND, so they could not
tell "not in this index yet" from "we know exactly why". This is that answer, made
first-class: the careers portal to go to directly, the honest reason, and the one path
that would change it (the employer authorising read-only access).

This file is DECLARATIVE. Nothing here is crawled, fetched or inferred at runtime. Each
`careers_url` was confirmed by ONE plain GET of the portal root, and `confirmed_by` says
what that GET actually showed: for nine entries the `<title>` names the employer; for
SenseTime the title was not retrieved and the evidence is the feishucdn asset fingerprint
on the employer's own host (reports/014 showed that a 200 alone is not enough:
`horizon.jobs.feishu.cn` is a different company). Where we could not confirm a host, the
URL stays None rather than a guess.

Entries are removed the day an employer becomes indexable (they authorise the scopes, or
move to an ATS that is publicly readable), because `service` consults the live index first
and only falls back to this list.

One entry is not Feishu: NIO 蔚来. Its own careers page publishes the roster in the clear,
and its edge security policy blocks this crawler (HTTP 567). Same rule, different door:
a bot-management policy the site owner configured is access control too (reports/020),
so the adapter is built and parked and the entry says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FEISHU_ATS = "feishu"

# One honest sentence, reused verbatim on every Feishu entry so the wording cannot drift.
FEISHU_REASON = (
    "This employer's careers site runs on Feishu Recruitment (飞书招聘), whose job-list API "
    "requires a client-computed request signature; we treat that as access control and do "
    "not work around it, so none of its postings are in this index."
)
# The same sentence for a person at the CLI, who gets the portal and nothing else.
FEISHU_REASON_ZH = "招聘站要求请求签名，我们视为访问控制、不绕过"

# The Feishu open-platform scopes that would let an employer grant read-only access to
# their public job posts without exposing anything else on their tenant. This is the
# employer's decision to make, and it is the only route that changes the answer above.
FEISHU_OPT_IN_SCOPES = ("hire:site:readonly", "hire:site_job_post:readonly")

FEISHU_OPT_IN = {
    "who": "the employer",
    "what": (
        "Authorise the read-only Feishu open-platform scopes for their recruitment site "
        "and job posts. Both are read-only: they expose the public careers site and its "
        "published postings, nothing about candidates, and they cannot buy rank or a "
        "lower ghost_score (both are locked pure functions)."
    ),
    "scopes": list(FEISHU_OPT_IN_SCOPES),
    "how": (
        "Open an employer-claim issue at https://github.com/gzchenhao/openhire/issues "
        "(template: Employer claim) or email gdchenhao@qq.com from a corporate address "
        "with the subject 'Employer claim'. Identity is verified by corporate domain, "
        "never by payment."
    ),
    # One clause for the hint sentence: "The employer can change this by <summary>."
    "summary": (
        "authorising the read-only Feishu open-platform scopes "
        + ", ".join(FEISHU_OPT_IN_SCOPES)
    ),
}

NIO_ATS = "first-party site (blocked by the site's security policy, HTTP 567)"
NIO_REASON = (
    "the employer's own careers page publishes the postings, but its edge security policy "
    "blocks this crawler; we do not work around security controls; the adapter is built "
    "and parked until NIO allowlists or authorizes us"
)
NIO_REASON_ZH = "雇主自己的招聘页公开了岗位，但站点的安全策略拦截了我们的抓取器（HTTP 567），我们不绕过安全控制"
NIO_OPT_IN = {
    "who": "the employer",
    "what": (
        "Allowlist this crawler on the careers site's edge security policy (the block "
        "page carries a request ID to quote to the site owner), or authorise the read-only "
        "Feishu open-platform scopes for the recruitment site and job posts. Either is "
        "read-only: it exposes the public roster, nothing about candidates, and it cannot "
        "buy rank or a lower ghost_score (both are locked pure functions)."
    ),
    "scopes": list(FEISHU_OPT_IN_SCOPES),
    "how": FEISHU_OPT_IN["how"],
    "summary": (
        "allowlisting this crawler on its careers site, or authorising the read-only "
        "Feishu open-platform scopes " + ", ".join(FEISHU_OPT_IN_SCOPES)
    ),
}


# --- Employers whose own site offers no readable job list (2026-10-08 survey, reports/060) ---
# A one-GET survey of 28 small employers in our target industry found no schema.org JobPosting
# markup anywhere; the Chinese ones either run Feishu Recruitment, publish only on the
# BOSS直聘 platform, or keep a careers page with no job list. The registry says which.
OWN_PAGE_ATS = "first-party page without a readable job list"
OWN_PAGE_OPT_IN = {
    "who": "the employer",
    "what": (
        "Publish the postings on the employer's own site in a machine-readable form "
        "(schema.org JobPosting JSON-LD, or a JSON feed) and tell us the URL; or move them to "
        "an ATS whose public board API we already read (Greenhouse, Lever, Ashby, Beisen, "
        "Moka); or authorise the read-only Feishu open-platform scopes for a recruitment "
        "site. All three are read-only: they expose the public postings, nothing about "
        "candidates, and they cannot buy rank or a lower ghost_score (both are locked pure "
        "functions)."
    ),
    "scopes": list(FEISHU_OPT_IN_SCOPES),
    "how": FEISHU_OPT_IN["how"],
    "summary": (
        "publishing a machine-readable careers page, moving to a publicly readable ATS, "
        "or authorising the read-only Feishu open-platform scopes "
        + ", ".join(FEISHU_OPT_IN_SCOPES)
    ),
}
PLATFORM_ONLY_ATS = "BOSS直聘 only (a platform, not the employer's own system)"
PLATFORM_ONLY_REASON = (
    "this employer publishes its postings only on the BOSS直聘 platform and its own site has "
    "no careers page; this index reads employers' own systems and never platforms, so none "
    "of its postings are here"
)
PLATFORM_ONLY_REASON_ZH = "雇主只在 BOSS 直聘上发布岗位，官网没有招聘页；我们只读雇主自己的系统，不读平台"

# A company that no longer exists is still something a seeker types. The entry keeps the
# dated facts and offers no opt-in, because there is nobody left to opt in.
CEASED_ATS = "none (the company has ceased operations)"

# Systems this index has not assessed or does not read yet (2026-10-20 survey, reports/084).
DINGTALK_ATS = "DingTalk recruiting 钉钉招聘 (not yet assessed)"
DINGTALK_REASON = (
    "this employer's careers site runs on DingTalk recruiting (钉钉招聘), a system this index "
    "has not assessed yet; until it is checked that its public pages answer without a "
    "signature, a login or a captcha, none of its postings are read"
)
DINGTALK_REASON_ZH = "雇主的招聘站用钉钉招聘，这个系统我们还没评估过；确认它的公开页不要签名、登录或验证码之前，我们不读"
MOKA_CAMPUS_ATS = "Moka campus portal (campus portals not read yet)"
DOVER_ATS = "Dover (app.dover.com; robots.txt closes its API to crawlers)"
SECURITY_BLOCK_ATS = "first-party site (behind a bot challenge)"
UNREACHED_ATS = "first-party site (did not answer our client; not yet assessed)"
OWN_SITE_UNASSESSED_ATS = "first-party site (reachable; its job list not yet assessed)"
GOOGLE_CAREERS_ATS = "Google Careers (not a system OpenHire reads)"
WORKDAY_REFUSED_ATS = "Workday (refuses our weekly read with HTTP 429)"
WORKDAY_REFUSED_REASON = (
    "the employer's Workday board answered our weekly read from GitHub's machines with "
    "a rate limit (HTTP 429) three weeks running, the last two at a slowed pace; we "
    "stop rather than work around it. A seeker's own assistant can still read it live with "
    "read_board from their own computer"
)
WORKDAY_REFUSED_REASON_ZH = (
    "雇主的 Workday 招聘页连续三周对我们从 GitHub 机器发出的每周读取回「请求太多」（HTTP 429），"
    "后两周已经放慢节奏；我们停下，不绕。求职者自己电脑上的助手仍可以用 read_board 现读"
)
NVIDIA_REFUSED_REASON = (
    "the employer's Workday board answered our weekly read from GitHub's machines with "
    "a rate limit (HTTP 429) partway through its list from 2026-11-17 and returned nothing "
    "on 2026-12-08 and 2026-12-14, at the slowed pace; we stop rather than work around it. "
    "A seeker's own assistant can still read it live with read_board from their own computer"
)
NVIDIA_REFUSED_REASON_ZH = (
    "雇主的 Workday 招聘页从 2026-11-17 起对我们从 GitHub 机器发出的每周读取在半路回「请求太多」（HTTP 429），"
    "2026-12-08 和 2026-12-14 两次一条也没读到，而且已经放慢节奏；我们停下，不绕。"
    "求职者自己电脑上的助手仍可以用 read_board 现读"
)
RIPPLING_REFUSED_ATS = "Rippling (refuses our reads with HTTP 403)"
RIPPLING_REFUSED_REASON = (
    "Rippling's job board answered every read of this employer with HTTP 403 on the weekly "
    "runs of 2026-12-21 and 2026-12-28 and on 2026-12-22 from the maintainer's own computer, "
    "after reading normally since 2026-10-30; we stop rather than work around it"
)
RIPPLING_REFUSED_REASON_ZH = (
    "Rippling 的招聘页从 2026-10-30 起一直读得到，2026-12-21 与 2026-12-28 两次每周读取、"
    "以及 2026-12-22 从维护者自己的电脑读，都回 HTTP 403；我们停下，不绕"
)
RIPPLING_REFUSED_VIEW = "Not checked in a browser; Rippling job boards are normally public without logging in."
RIPPLING_REFUSED_VIEW_ZH = "还没用浏览器核过；Rippling 招聘页通常不登录也能看"
WORKDAY_REFUSED_VIEW = "Not checked in a browser; Workday career sites are normally public without logging in."
WORKDAY_REFUSED_VIEW_ZH = "还没用浏览器核过；Workday 招聘页通常不登录也能看"
DAYEE_ATS = "Dayee wecruit 大易 (hotjob.cn, not yet assessed)"
DAYEE_REASON = (
    "this employer's careers site runs on Dayee wecruit (大易, hotjob.cn), a system this index "
    "has not assessed yet; until it is checked that its list answers without a signature, a "
    "login or a captcha, none of its postings are read"
)
DAYEE_REASON_ZH = "雇主的招聘站用大易 wecruit（hotjob.cn），这个系统我们还没评估过；确认它的岗位列表不要签名、登录或验证码之前，我们不读"
FEISHU_VIA_OWN_PAGE_VIEW = (
    "The employer's page links to its Feishu Recruitment portal; there, in a browser without "
    "logging in, the job list and full descriptions are visible, with no posting date "
    "(checked on one Feishu portal on 2026-10-15)."
)
FEISHU_VIA_OWN_PAGE_VIEW_ZH = "雇主自己的页面链到它的飞书招聘门户；在那边浏览器打开、不登录，能看岗位列表和完整职位描述，没有发布日期（2026-10-15 在一家飞书门户上核过）"

# What a person sees on the portal in a browser without logging in. Only what was seen:
# the Feishu line rests on one portal opened in a browser on 2026-10-15 (星动纪元, by the
# maintainer's local session, no login, no API call); an entry can override it.
PORTAL_VIEW = {
    FEISHU_ATS: (
        "In a browser, without logging in: the job list and each posting's full description. "
        "The pages show no posting date. (Checked on one Feishu portal on 2026-10-15.)"
    ),
}
PORTAL_VIEW_ZH = {
    FEISHU_ATS: "浏览器打开、不登录：能看岗位列表和每条的完整职位描述；页面上没有发布日期（2026-10-15 在一家飞书门户上核过）",
}

# The three sectors this index covers, and what a seeker types for each.
SECTORS = ("autonomous_driving", "embodied_ai", "ai_infra", "semiconductors", "battery", "aerospace", "finance")
SECTOR_ALIASES = {
    "autonomous_driving": ("autonomous driving", "autonomous_driving", "av", "self-driving", "adas",
                           "自动驾驶", "智驾", "智能驾驶"),
    "embodied_ai": ("embodied ai", "embodied_ai", "embodied", "robotics", "robot", "humanoid",
                    "具身", "具身智能", "机器人", "人形机器人"),
    "ai_infra": ("ai infra", "ai_infra", "ai", "llm", "foundation models", "大模型", "人工智能"),
    "finance": ("finance", "financial services", "banking", "bank", "insurance", "asset management",
                "hedge fund", "trading", "金融", "银行", "銀行", "保险", "保險", "证券", "證券", "券商", "资管", "基金", "投行"),
    "semiconductors": ("semiconductors", "semiconductor", "semis", "chips", "chip", "芯片", "半导体", "半導體", "集成电路"),
    "battery": ("battery", "batteries", "ev battery", "动力电池", "电池", "電池", "锂电", "新能源电池"),
    "aerospace": ("aerospace", "space", "evtol", "drones", "商业航天", "航天", "低空", "低空经济", "无人机"),
}
SECTOR_NAMES_ZH = {"autonomous_driving": "自动驾驶", "embodied_ai": "具身智能", "ai_infra": "AI 基础设施与大模型",
                   "semiconductors": "芯片与半导体", "battery": "动力电池", "aerospace": "商业航天与低空",
                   "finance": "金融（香港）"}


@dataclass(frozen=True)
class NotIndexedEmployer:
    id: str                       # our stable slug, same convention as companies.id
    name: str                     # bilingual display name, as the index would show it
    aliases: tuple[str, ...]      # what a seeker actually types, in either language
    careers_url: str | None       # the employer's own portal; None when unconfirmed
    # What the one confirming GET showed. "title" means the page <title> named the
    # employer; anything else names the weaker evidence so nobody claims a title for it.
    confirmed_by: str = "title"
    ats: str = FEISHU_ATS
    reason: str = FEISHU_REASON
    reason_zh: str = FEISHU_REASON_ZH
    employer_opt_in: dict = field(default_factory=lambda: dict(FEISHU_OPT_IN))
    sector: str = ""              # one of SECTORS
    last_checked: str = "2026-09-23"   # the day careers_url was last confirmed
    portal_view: str | None = None     # overrides PORTAL_VIEW[ats]
    portal_view_zh: str | None = None

    @property
    def visible_without_login(self) -> str | None:
        return self.portal_view or PORTAL_VIEW.get(self.ats)

    @property
    def visible_without_login_zh(self) -> str | None:
        return self.portal_view_zh or PORTAL_VIEW_ZH.get(self.ats)

    @property
    def ceased(self) -> bool:
        return self.ats == CEASED_ATS

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "aliases": list(self.aliases),
            "careers_url": self.careers_url,
            "ats": self.ats,
            "indexed": False,
            "reason": self.reason,
            "reason_zh": self.reason_zh,
            "employer_opt_in": dict(self.employer_opt_in),
            "sector": self.sector,
            "visible_without_login": self.visible_without_login,
            "visible_without_login_zh": self.visible_without_login_zh,
            "last_checked": self.last_checked,
        }


# --- The two domestic deep tech censuses (2026-12-27 and 2026-12-29, reports/176 and 179) ---
# A read-only session followed each employer's own site to its careers link and stopped there.
# What it could not read is registered below, one line an employer, by what stood in the way.
# Nothing was opened in a browser, and every entry says so.
CENSUS_NOT_OPENED_VIEW = "Not opened in a browser by us; the address is the one the employer's own site gives."
CENSUS_NOT_OPENED_VIEW_ZH = "我们没有用浏览器打开核过；地址是雇主官网自己给出的"
BEISEN_LEGACY_ATS = "Beisen legacy portal 北森旧版门户 (no reader yet)"
BEISEN_LEGACY_REASON = (
    "this employer's careers site runs on an older build of the Beisen portal, which answers "
    "our Beisen reader with a web page instead of the job list; this index has no reader for "
    "that build yet, so none of its postings are read (the gap is on our side, not the employer's)"
)
BEISEN_LEGACY_REASON_ZH = "雇主的招聘站是北森的旧版门户，对我们的北森读取器回的是网页而不是岗位列表；这一版我们还没有读取器（缺口在我们这边，不在雇主）"
BEISEN_OWN_DOMAIN_ATS = "Beisen portal on the employer's own domain (tenant address not published)"
BEISEN_OWN_DOMAIN_REASON = (
    "this employer's careers site is a Beisen portal on the employer's own domain; our Beisen "
    "reader needs the zhiye.com tenant address, the employer's site does not give one, and we "
    "do not guess tenant names, so none of its postings are read"
)
BEISEN_OWN_DOMAIN_REASON_ZH = "雇主的招聘站是挂在自己域名上的北森门户；我们的北森读取器要用 zhiye.com 的租户地址，雇主官网没有给出，我们不猜租户名，所以不读"
PLATFORMS_ONLY_ATS = "job platforms only (not the employer's own system)"
SITE_REFUSED_ATS = "first-party site (refused our client)"


def _census_feishu(id, name, aliases, url, sector, day):
    return NotIndexedEmployer(
        id=id, name=name, aliases=aliases, careers_url=url,
        confirmed_by=(f"the employer's own site links to this Feishu Recruitment address "
                      f"(read-only census, {day}); the portal itself was not opened"),
        sector=sector, last_checked=day)


def _census_dayee(id, name, aliases, url, sector, day):
    return NotIndexedEmployer(
        id=id, name=name, aliases=aliases, careers_url=url,
        confirmed_by=(f"the employer's own site links to this Dayee wecruit address "
                      f"(read-only census, {day}); the site itself was not opened"),
        ats=DAYEE_ATS, reason=DAYEE_REASON, reason_zh=DAYEE_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector=sector, last_checked=day,
        portal_view=CENSUS_NOT_OPENED_VIEW, portal_view_zh=CENSUS_NOT_OPENED_VIEW_ZH)


def _census_beisen_legacy(id, name, aliases, url, sector, day):
    return NotIndexedEmployer(
        id=id, name=name, aliases=aliases, careers_url=url,
        confirmed_by=(f"the employer's own site links to this Beisen address (read-only census, {day}); "
                      "one read with our Beisen reader got HTTP 200 with a body that is not JSON"),
        ats=BEISEN_LEGACY_ATS, reason=BEISEN_LEGACY_REASON, reason_zh=BEISEN_LEGACY_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector=sector, last_checked=day,
        portal_view=CENSUS_NOT_OPENED_VIEW, portal_view_zh=CENSUS_NOT_OPENED_VIEW_ZH)


def _census_beisen_own_domain(id, name, aliases, url, sector, day):
    return NotIndexedEmployer(
        id=id, name=name, aliases=aliases, careers_url=url,
        confirmed_by=(f"the employer's own site links to this address, whose pages load Beisen's "
                      f"portal assets (read-only census, {day}); it was not read"),
        ats=BEISEN_OWN_DOMAIN_ATS, reason=BEISEN_OWN_DOMAIN_REASON, reason_zh=BEISEN_OWN_DOMAIN_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector=sector, last_checked=day,
        portal_view=CENSUS_NOT_OPENED_VIEW, portal_view_zh=CENSUS_NOT_OPENED_VIEW_ZH)


def _census_platforms(id, name, aliases, homepage, sector, day, platforms, platforms_zh):
    return NotIndexedEmployer(
        id=id, name=name, aliases=aliases, careers_url=homepage,
        confirmed_by=(f"the employer's own site sends applicants to {platforms} and lists no "
                      f"jobs itself (read-only census, {day})"),
        ats=PLATFORMS_ONLY_ATS,
        reason=(f"this employer's own site sends applicants to {platforms} and has no job list of "
                "its own; this index reads employers' own systems and never platforms, so none of "
                "its postings are here"),
        reason_zh=f"雇主官网把求职者引到{platforms_zh}，自己没有岗位列表；我们只读雇主自己的系统，不读平台",
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector=sector, last_checked=day,
        portal_view=(f"The link is the employer's homepage; its careers link leads to {platforms}, "
                     "which decide what they show without a login."),
        portal_view_zh=f"链接是雇主官网首页；它的招聘入口通到{platforms_zh}，不登录能看到什么由平台决定")


def _census_site_refused(id, name, aliases, url, sector, day, status):
    status_zh = "一个人机验证页" if status == "a bot-check page" else status
    return NotIndexedEmployer(
        id=id, name=name, aliases=aliases, careers_url=None,
        confirmed_by=f"not confirmed: the employer's own website answered our one request with {status} ({day})",
        ats=SITE_REFUSED_ATS,
        reason=(f"the employer's own website answered our one request with {status} on {day}, so we "
                "could not see which system its careers page runs on; we stop rather than work around it"),
        reason_zh=f"雇主官网对我们的一次请求回了 {status_zh}（{day}），所以没能看到它的招聘页用的是哪个系统；我们停下，不绕",
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector=sector, last_checked=day)


# Portal roots. Confirmed by <title> on 2026-09-23 unless the entry's confirmed_by says
# otherwise.
NOT_INDEXED: tuple[NotIndexedEmployer, ...] = (
    NotIndexedEmployer(
        id="momenta", name="Momenta 魔门塔",
        aliases=("momenta", "魔门塔", "初速度"),
        careers_url="https://momenta.jobs.feishu.cn/",          # reports/014: "Momenta Talent"
        sector="autonomous_driving",
    ),
    NotIndexedEmployer(
        id="ponyai", name="小马智行 Pony.ai",
        aliases=("pony.ai", "pony ai", "ponyai", "pony", "小马智行", "小马"),
        careers_url="https://ponyai.jobs.feishu.cn/ponyai/",    # reports/014
        sector="autonomous_driving",
    ),
    NotIndexedEmployer(
        id="agibot", name="智元机器人 AgiBot",
        aliases=("agibot", "agirobot", "智元机器人", "智元"),
        careers_url="https://agirobot.jobs.feishu.cn/",
        sector="embodied_ai",
    ),
    NotIndexedEmployer(
        id="minimax", name="MiniMax 稀宇科技",
        aliases=("minimax", "稀宇科技", "稀宇"),
        careers_url="https://vrfi1sk8a0.jobs.feishu.cn/",       # <title>加入MiniMax</title>
        sector="ai_infra",
    ),
    NotIndexedEmployer(
        id="zhipu", name="智谱 Zhipu AI",
        aliases=("zhipu", "zhipu ai", "zhipuai", "智谱", "智谱华章", "智谱ai"),
        careers_url="https://zhipu-ai.jobs.feishu.cn/",         # <title>加入北京智谱华章科技有限公司</title>
        sector="ai_infra",
    ),
    NotIndexedEmployer(
        id="sensetime", name="商汤科技 SenseTime",
        aliases=("sensetime", "商汤科技", "商汤"),
        # Custom domain. The page <title> was NOT retrieved; what the GET showed is the
        # Feishu Recruitment white label's feishucdn asset fingerprint served from the
        # employer's own host, which is what puts it on this list.
        careers_url="https://hr-jobs.sensetime.com/",
        confirmed_by="feishucdn asset fingerprint on hr-jobs.sensetime.com; title not retrieved",
        sector="ai_infra",
    ),
    NotIndexedEmployer(
        id="limx", name="逐际动力 LimX Dynamics",
        aliases=("limx", "limx dynamics", "limxdynamics", "逐际动力", "逐际"),
        careers_url="https://career.limxdynamics.com/",         # reports/014: Feishu white label
        sector="embodied_ai",
    ),
    NotIndexedEmployer(
        id="xsquare", name="自变量机器人 X Square Robot",
        aliases=("x square", "xsquare", "x square robot", "x2 robot", "x2-robot",
                 "自变量机器人", "自变量"),
        careers_url="https://x2-robot.jobs.feishu.cn/",         # <title>加入自变量机器人 | 社会招聘</title>
        sector="embodied_ai",
    ),
    NotIndexedEmployer(
        id="spiritai", name="千寻智能 Spirit AI",
        aliases=("spirit ai", "spiritai", "spirit-ai", "千寻智能", "千寻"),
        careers_url="https://nwd4iy9rd2s.jobs.feishu.cn/",      # <title>加入千寻智能（杭州）科技有限公司</title>
        sector="embodied_ai",
    ),
    NotIndexedEmployer(
        id="booster", name="加速进化 Booster Robotics",
        aliases=("booster", "booster robotics", "加速进化"),
        careers_url="https://booster.jobs.feishu.cn/",          # <title>Join Booster Robotics</title>
        sector="embodied_ai",
    ),
    # 2026-10-08 survey (reports/060). Confirmed by <title> on that day.
    NotIndexedEmployer(
        id="noematrix", name="穹彻智能 Noematrix",
        aliases=("noematrix", "穹彻智能", "穹彻"),
        # Its own page (www.noematrix.ai/join-us, <title>加入我们 | 穹彻智能</title>) links to
        # this Feishu tenant, which belongs to 非夕 Flexiv: <title>加入穹彻智能</title>.
        careers_url="https://flexivrobotics.jobs.feishu.cn/971932",
        sector="embodied_ai", last_checked="2026-10-08",
    ),
    NotIndexedEmployer(
        id="engineai", name="众擎机器人 EngineAI",
        aliases=("engineai", "engine ai", "众擎机器人", "众擎"),
        careers_url="https://dx3a2bminsq.jobs.feishu.cn/",      # <title>加入深圳市众擎机器人科技有限公司</title>
        sector="embodied_ai", last_checked="2026-10-08",
    ),
    # 2026-10-20 survey by the maintainer's local session (reports/084): found from the
    # employers' own careers pages, opened in a browser without logging in.
    NotIndexedEmployer(
        id="flexiv", name="非夕科技 Flexiv",
        aliases=("flexiv", "flexiv robotics", "非夕科技", "非夕"),
        careers_url="https://www.flexiv.cn/join",
        confirmed_by=("opened in a browser on 2026-10-20: the employer's join page links to its "
                      "Feishu Recruitment tenant flexivrobotics.jobs.feishu.cn"),
        sector="embodied_ai", last_checked="2026-10-20",
        portal_view=FEISHU_VIA_OWN_PAGE_VIEW, portal_view_zh=FEISHU_VIA_OWN_PAGE_VIEW_ZH,
    ),
    NotIndexedEmployer(
        id="baichuan", name="百川智能 Baichuan AI",
        aliases=("baichuan", "baichuan ai", "百川智能", "百川"),
        careers_url="https://careers.baichuan-inc.com/",
        confirmed_by=("opened in a browser on 2026-10-20: the employer's careers site links to its "
                      "Feishu Recruitment tenant cq6qe6bvfr6.jobs.feishu.cn"),
        sector="ai_infra", last_checked="2026-10-20",
        portal_view=FEISHU_VIA_OWN_PAGE_VIEW, portal_view_zh=FEISHU_VIA_OWN_PAGE_VIEW_ZH,
    ),
    # 2026-10-21, the Hong Kong survey (reports/086): Hong Kong-listed, careers on Feishu.
    NotIndexedEmployer(
        id="hesai", name="禾赛科技 Hesai",
        aliases=("hesai", "hesai technology", "禾赛科技", "禾赛"),
        careers_url="https://www.hesaitech.com/cn/careers",
        confirmed_by=("opened in a browser without logging in on 2026-10-22: the careers page links "
                      "its social, campus and internship hiring to the Feishu Recruitment tenant "
                      "kwh0jtf778.jobs.feishu.cn"),
        sector="autonomous_driving", last_checked="2026-10-22",
        portal_view=("The employer's careers page links to its Feishu Recruitment portal; in a browser "
                     "without logging in, the social-hiring list showed 160 postings with full "
                     "descriptions, city and category, and no posting date (checked 2026-10-22)."),
        portal_view_zh="雇主官网招聘页链到它的飞书招聘门户；浏览器打开、不登录，社招列表显示 160 个岗位，带完整职位描述、城市和类别，没有发布日期（2026-10-22 核过）",
    ),
    # Not Feishu. The page itself is public (a plain curl GET on 2026-09-23 returned the
    # 1,784-row roster inside __NEXT_DATA__, see ats/nio.py), and the same GET from this
    # crawler's HTTP client answers 567 with a Tencent Cloud EdgeOne security-policy page.
    # The adapter and its tests exist; seed/candidates.py keeps the row parked.
    NotIndexedEmployer(
        id="nio", name="蔚来 NIO",
        aliases=("蔚来", "nio", "蔚来汽车", "nio inc"),
        careers_url="https://www.nio.cn/careers/jobs",
        confirmed_by=(
            "plain GET on 2026-09-23 returned the roster to curl and HTTP 567 (EdgeOne "
            "security policy page) to this crawler's client; see ats/nio.py"
        ),
        ats=NIO_ATS,
        reason=NIO_REASON,
        reason_zh=NIO_REASON_ZH,
        employer_opt_in=dict(NIO_OPT_IN),
        sector="autonomous_driving",
        portal_view="The careers page lists every posting publicly; a browser shows it (a plain request on 2026-09-23 returned the full roster).",
        portal_view_zh="招聘页公开列出全部岗位，浏览器就能看（2026-09-23 一次普通请求拿到了完整名单）",
    ),
    # --- 2026-10-08 survey (reports/060): no readable job list on the employer's own site ---
    NotIndexedEmployer(
        id="deeprobotics", name="云深处科技 DeepRobotics",
        aliases=("deeprobotics", "deep robotics", "云深处科技", "云深处"),
        careers_url="https://www.deeprobotics.cn/",
        confirmed_by=(
            "homepage <title> names the employer; its 加入我们 link goes to zhipin.com "
            "(BOSS直聘) and the in-page jobs anchor is commented out; there is no careers page"
        ),
        ats=PLATFORM_ONLY_ATS,
        reason=PLATFORM_ONLY_REASON,
        reason_zh=PLATFORM_ONLY_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-08",
        portal_view="The link is the employer's homepage; its 加入我们 link leads to BOSS直聘, a platform that decides what it shows without a login.",
        portal_view_zh="链接是公司官网；官网的「加入我们」指向 BOSS 直聘（平台，不登录能看到多少由 BOSS 直聘决定）",
    ),
    NotIndexedEmployer(
        id="ai2robotics", name="智平方 AI2 Robotics",
        aliases=("ai2robotics", "ai2 robotics", "ai² robotics", "智平方科技", "智平方"),
        careers_url="https://ai2robotics.com/joinus/",           # <title>加入我们 - 智平方科技</title>
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own careers page lists no postings and takes applications by "
            "email, so there is nothing machine-readable for this index to read"
        ),
        reason_zh="雇主官网的招聘页没有岗位列表，只给了投递邮箱，没有可读的岗位数据",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-08",
        portal_view="The page lists no postings; it gives an email address for applications.",
        portal_view_zh="页面没有岗位列表，只给了投递邮箱",
    ),
    NotIndexedEmployer(
        id="qcraft", name="轻舟智航 QCraft",
        aliases=("qcraft", "轻舟智航", "轻舟"),
        careers_url="https://www.qcraft.ai/cn/careers",          # <title>轻舟智航-成为全球领先的通用物理AI公司</title>
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own careers page collects résumés through a Feishu form and lists "
            "no postings, so there is nothing machine-readable for this index to read"
        ),
        reason_zh="雇主官网的招聘页只放了一个飞书收简历表单，没有岗位列表",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-10-08",
        portal_view="The page lists no postings; it collects résumés through a Feishu form.",
        portal_view_zh="页面没有岗位列表，只有一个飞书收简历表单",
    ),
    NotIndexedEmployer(
        id="phigent", name="鉴智机器人 PhiGent Robotics",
        aliases=("phigent", "phigent robotics", "鉴智机器人", "鉴智"),
        careers_url="https://www.phigent.ai/",                   # <title>PhiGent</title>, a 439-byte JS shell
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own site is a JavaScript application that exposes no job list to "
            "a plain GET; we do not execute a site's scripts, so there is nothing for this "
            "index to read"
        ),
        reason_zh="雇主官网是纯 JS 应用，普通请求拿不到岗位列表；我们不执行站点脚本",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-10-08",
        portal_view="A JavaScript site that a browser renders; whether it shows a job list has not been checked.",
        portal_view_zh="纯 JS 网站，浏览器能打开；里面有没有岗位列表还没核过",
    ),
    NotIndexedEmployer(
        id="noetix", name="松延动力 Noetix Robotics",
        aliases=("noetix", "noetix robotics", "松延动力", "松延"),
        careers_url="https://www.noetixrobotics.com/recruitment/jobs",  # <title>职位列表-北京松延动力科技集团股份有限公司官网</title>
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own careers page loads its postings from the site's own API, "
            "which the site's robots.txt disallows; we honour robots.txt, so none of its "
            "postings are here"
        ),
        reason_zh="雇主官网的岗位列表来自它自己的接口，而站点 robots.txt 禁止抓取该接口；我们遵守 robots",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-08",
        portal_view="A browser shows the job list; the page loads it from the site's own API, which robots.txt closes to crawlers.",
        portal_view_zh="浏览器打开能看到岗位列表；页面从站点自己的接口加载，robots.txt 不让爬虫读这个接口",
    ),
    # --- 2026-10-20 survey (reports/084): own pages without a readable, dated list ---
    NotIndexedEmployer(
        id="psibot", name="灵初智能 PsiBot",
        aliases=("psibot", "psi bot", "灵初智能", "灵初"),
        careers_url="https://www.psibot.ai/careers_zh/",
        confirmed_by=("opened in a browser on 2026-10-20: the careers page has no job list and "
                      "links to zhipin.com (BOSS直聘) for its roles"),
        ats=PLATFORM_ONLY_ATS,
        reason=(
            "this employer's careers page links only to the BOSS直聘 platform for its postings; "
            "this index reads employers' own systems and never platforms, so none of its "
            "postings are here"
        ),
        reason_zh="雇主官网的招聘页只链到 BOSS 直聘；我们只读雇主自己的系统，不读平台",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-20",
        portal_view="The careers page introduces the company and sends you to BOSS直聘 for the roles.",
        portal_view_zh="招聘页是公司介绍，岗位要到 BOSS 直聘上看",
    ),
    NotIndexedEmployer(
        id="inspire", name="因时机器人 Inspire Robots",
        aliases=("inspire robots", "inspire-robots", "因时机器人", "因时"),
        careers_url="https://www.inspire-robots.com/about%20us/joinus/",
        confirmed_by="opened in a browser on 2026-10-20: the employer's own page lists 7 job titles, with no dates",
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own careers page lists job titles as plain text, with no posting "
            "dates and no machine-readable data, so there is nothing this index can date or keep current"
        ),
        reason_zh="雇主官网的招聘页只用文字列了岗位名，没有发布日期，也没有可读的岗位数据",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-20",
        portal_view="A browser shows 7 job titles (mechanical, embedded, sales and assembly roles); no dates.",
        portal_view_zh="浏览器能看到 7 个岗位名（机械、嵌入式、销售、装配等），没有日期",
    ),
    NotIndexedEmployer(
        id="linkerbot", name="灵心巧手 Linkerbot",
        aliases=("linkerbot", "灵心巧手"),
        careers_url="https://www.linkerbot.cn/about/join",
        confirmed_by=("opened in a browser on 2026-10-20: the employer's own page lists its roles "
                      "and duties and takes applications by email; no dates"),
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own careers page lists its roles as page text and takes applications "
            "by email, with no posting dates and no machine-readable data"
        ),
        reason_zh="雇主官网的招聘页把岗位写成页面文字、邮箱投递，没有发布日期，也没有可读的岗位数据",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-20",
        portal_view="A browser shows the full list of roles with their duties; applications go by email.",
        portal_view_zh="浏览器能看到完整的岗位和职责，邮箱投递",
    ),
    NotIndexedEmployer(
        id="lightwheel", name="光轮智能 Lightwheel",
        aliases=("lightwheel", "lightwheel ai", "光轮智能", "光轮"),
        careers_url="https://lightwheel.ai/careers",
        confirmed_by="opened in a browser on 2026-10-20: 2 open positions (Palo Alto), applications by email, no dates",
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's own careers page lists a few roles as page text and takes "
            "applications by email, with no posting dates and no machine-readable data"
        ),
        reason_zh="雇主官网的招聘页只用文字列了几个岗位、邮箱投递，没有发布日期，也没有可读的岗位数据",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-20",
        portal_view="A browser shows 2 open positions in Palo Alto; applications go by email.",
        portal_view_zh="浏览器能看到 2 个岗位（美国 Palo Alto），邮箱投递",
    ),
    NotIndexedEmployer(
        id="infinigence", name="无问芯穹 Infinigence",
        aliases=("infinigence", "infinigence ai", "infini-ai", "无问芯穹"),
        careers_url="https://www.infinigence-ai.com/join-usnow.html",
        confirmed_by=("opened in a browser on 2026-10-20: the join page is an empty shell (about "
                      "5 KB of HTML, no text, no iframe, no recruiting-system link)"),
        ats=OWN_PAGE_ATS,
        reason=(
            "the employer's join page carries no job list at all (an empty page shell with no "
            "recruiting-system link), so there is nothing for this index to read"
        ),
        reason_zh="雇主官网的招聘页是空壳，没有岗位列表，也没有招聘系统链接",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="ai_infra", last_checked="2026-10-20",
        portal_view="The page loads empty in a browser: no roles and no link to a recruiting system.",
        portal_view_zh="浏览器打开是空白页：没有岗位，也没有招聘系统链接",
    ),
    # --- Systems not assessed or not read yet (reports/084) ---
    NotIndexedEmployer(
        id="rokae", name="珞石机器人 Rokae",
        aliases=("rokae", "珞石机器人", "珞石"),
        careers_url="https://www.rokae.com/cn/about/107/Careers.html",
        confirmed_by=("opened in a browser on 2026-10-20: the employer's careers page links to a "
                      "DingTalk recruiting portal (app135149.eapps.dingtalkcloud.com/campus-recruitment/luoshi/100004651)"),
        ats=DINGTALK_ATS, reason=DINGTALK_REASON, reason_zh=DINGTALK_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-20",
        portal_view="The employer's page links to its DingTalk recruiting portal; what that portal shows without a login has not been checked.",
        portal_view_zh="雇主页面链到它的钉钉招聘门户；那边不登录能看到什么还没核过",
    ),
    NotIndexedEmployer(
        id="horizon", name="地平线 Horizon Robotics",
        aliases=("horizon robotics", "horizon", "地平线机器人", "地平线"),
        careers_url="https://wecruit.hotjob.cn/SU64819a4f2f9d2433ba8b043a/pb/social.html",
        confirmed_by=("opened in a browser without logging in on 2026-10-22: the employer's link "
                      "www.hotjob.cn/wt/Horizon redirects to its Dayee wecruit site, whose social-hiring "
                      "list needs no login and no captcha; the list API has not been assessed"),
        ats=DAYEE_ATS, reason=DAYEE_REASON, reason_zh=DAYEE_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-10-22",
        portal_view=("In a browser without logging in, the list showed 281 open roles with title, "
                     "function, hiring entity and city, 12 a page; no posting date, and each "
                     "description opens on its own page (checked 2026-10-22)."),
        portal_view_zh="浏览器不登录能看列表：281 个在招岗位，带职位名、序列、用人实体和城市，每页 12 条；没有发布日期，职位描述要点开另一页（2026-10-22 核过）",
    ),
    NotIndexedEmployer(
        id="baai", name="北京智源人工智能研究院 BAAI",
        aliases=("baai", "beijing academy of artificial intelligence", "智源研究院", "智源"),
        careers_url="https://app.mokahr.com/campus-recruitment/baai/42174",
        confirmed_by=("found on the employer's site on 2026-10-20; the portal is Moka's campus "
                      "build, which this index's Moka reader does not open (HTTP 404 on the social path)"),
        ats=MOKA_CAMPUS_ATS,
        reason=(
            "the employer publishes a Moka campus-recruiting portal only; this index reads Moka's "
            "social-hiring portals and has not added campus portals yet, so none of its postings "
            "are here (the gap is on our side, not the employer's)"
        ),
        reason_zh="雇主只开了 Moka 校招门户；我们目前只读 Moka 社招门户，校招门户还没接上（缺口在我们这边，不在雇主）",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="ai_infra", last_checked="2026-10-20",
        portal_view="A browser opens the campus-recruiting portal; this index has not read it yet.",
        portal_view_zh="浏览器能打开它的校招门户；我们还没读",
    ),
    # --- 2026-10-30 (reports/122): Dover boards and a challenge page ---
    NotIndexedEmployer(
        id="weave-robotics", name="Weave Robotics",
        aliases=("weave robotics", "weave", "weaverobotics"),
        careers_url="https://app.dover.com/jobs/weaverobotics",
        confirmed_by="HTTP 200 on 2026-10-30; the page is an app shell that loads its list from app.dover.com/api/",
        ats=DOVER_ATS,
        reason=(
            "the employer's board is on Dover, whose page loads the job list from app.dover.com/api/, "
            "and Dover's robots.txt disallows /api/; we honour robots.txt, so none of its postings are here"
        ),
        reason_zh="雇主的招聘板在 Dover 上，岗位列表从 app.dover.com/api/ 加载，而 Dover 的 robots.txt 禁止抓取 /api/；我们遵守 robots",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-30",
        portal_view="A browser shows the job list; the page loads it from Dover's API, which robots.txt closes to crawlers.",
        portal_view_zh="浏览器打开能看到岗位列表；页面从 Dover 的接口加载，robots.txt 不让爬虫读这个接口",
    ),
    NotIndexedEmployer(
        id="scythe-robotics", name="Scythe Robotics",
        aliases=("scythe robotics", "scythe", "scytherobotics"),
        careers_url="https://app.dover.com/jobs/scytherobotics",
        confirmed_by="HTTP 200 on 2026-10-30; scytherobotics.com/careers leads here; the page loads its list from app.dover.com/api/",
        ats=DOVER_ATS,
        reason=(
            "the employer's board is on Dover, whose page loads the job list from app.dover.com/api/, "
            "and Dover's robots.txt disallows /api/; we honour robots.txt, so none of its postings are here"
        ),
        reason_zh="雇主的招聘板在 Dover 上，岗位列表从 app.dover.com/api/ 加载，而 Dover 的 robots.txt 禁止抓取 /api/；我们遵守 robots",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="embodied_ai", last_checked="2026-10-30",
        portal_view="A browser shows the job list; the page loads it from Dover's API, which robots.txt closes to crawlers.",
        portal_view_zh="浏览器打开能看到岗位列表；页面从 Dover 的接口加载，robots.txt 不让爬虫读这个接口",
    ),
    NotIndexedEmployer(
        id="innoviz", name="Innoviz Technologies",
        aliases=("innoviz", "innoviz technologies"),
        careers_url="https://innoviz.tech/careers",
        confirmed_by="not confirmed by title: on 2026-10-30 every page on innoviz.tech, robots.txt included, answered a bot-challenge page",
        ats=SECURITY_BLOCK_ATS,
        reason=(
            "the employer's site answers our client with a bot-challenge page; we treat that as access "
            "control and stop, so none of its postings are here"
        ),
        reason_zh="雇主官网对我们的客户端回人机验证页；我们把它当作访问控制，停下不读",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-10-30",
        portal_view="Not checked in a browser; the site serves a bot challenge to non-browser clients.",
        portal_view_zh="还没用浏览器核过；站点对非浏览器客户端回人机验证页",
    ),
    # 2026-11-03 (reports/135): the big employers missing from the index, each checked with our
    # own client from the default network. Nobody probed a block; robots.txt respected.
    NotIndexedEmployer(
        id="tesla", name="特斯拉 Tesla",
        aliases=("tesla", "特斯拉", "tesla optimus", "tesla autopilot"),
        careers_url="https://www.tesla.com/careers/search",
        confirmed_by="not confirmed by title: on 2026-11-03 the careers search and robots.txt both answered Access Denied (403)",
        ats=SECURITY_BLOCK_ATS,
        reason="the employer's site answers our client with Access Denied; we treat that as access control and stop",
        reason_zh="雇主官网对我们的客户端回「Access Denied」；我们把它当作访问控制，停下不读",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser; the site denies non-browser clients.",
        portal_view_zh="还没用浏览器核过；站点拒绝非浏览器客户端",
    ),
    NotIndexedEmployer(
        id="baidu-apollo", name="百度 Apollo",
        aliases=("baidu apollo", "apollo", "百度apollo", "百度 apollo", "萝卜快跑", "百度"),
        careers_url="https://talent.baidu.com/jobs/social",
        confirmed_by="title: 百度校园招聘 (2026-11-03)",
        ats=OWN_PAGE_ATS,
        reason="the employer's careers site is a script-built app with no list this index can read",
        reason_zh="雇主招聘站是脚本渲染的网页应用，没有我们能读的岗位列表",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser; the page builds its list with scripts.",
        portal_view_zh="还没用浏览器核过；页面用脚本生成岗位列表",
    ),
    NotIndexedEmployer(
        id="huawei", name="华为 Huawei",
        aliases=("huawei", "华为", "华为车bu", "乾崑", "huawei ads"),
        careers_url="https://career.huawei.com/cn",
        confirmed_by="not confirmed by title: answered on the identical retry (2026-11-03)",
        ats=OWN_PAGE_ATS,
        reason="the employer's careers site is a script-built app with no list this index can read",
        reason_zh="雇主招聘站是脚本渲染的网页应用，没有我们能读的岗位列表",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser; the page builds its list with scripts.",
        portal_view_zh="还没用浏览器核过；页面用脚本生成岗位列表",
    ),
    NotIndexedEmployer(
        id="xpeng-motors", name="小鹏汽车 XPeng Motors",
        aliases=("xpeng motors", "xpeng", "小鹏汽车", "小鹏集团"),
        careers_url="https://xiaopeng.jobs.feishu.cn/",          # <title>加入小鹏集团</title>
        sector="autonomous_driving", last_checked="2026-11-03",
    ),
    NotIndexedEmployer(
        id="byd", name="比亚迪 BYD",
        aliases=("byd", "比亚迪"),
        careers_url="https://job.byd.com/",
        confirmed_by="title: 比亚迪人力资源服务平台 (from the maintainer's machine on 2026-11-03; the cloud network had the connection reset twice)",
        ats=OWN_SITE_UNASSESSED_ATS,
        reason="the employer runs its own careers site, which this index has no reader for yet",
        reason_zh="雇主招聘站是自建系统，我们还没有它的读取器",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser yet.",
        portal_view_zh="还没用浏览器核过",
    ),
    NotIndexedEmployer(
        id="xiaomi-ev", name="小米汽车 Xiaomi EV",
        aliases=("xiaomi ev", "xiaomi auto", "小米汽车", "小米"),
        careers_url="https://hr.xiaomi.com/",
        confirmed_by="title: 小米招聘 (from the maintainer's machine on 2026-11-03; the cloud network timed out twice)",
        ats=OWN_SITE_UNASSESSED_ATS,
        reason="the employer runs its own careers site, which this index has no reader for yet",
        reason_zh="雇主招聘站是自建系统，我们还没有它的读取器",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser yet.",
        portal_view_zh="还没用浏览器核过",
    ),
    NotIndexedEmployer(
        id="didi-autonomous", name="滴滴自动驾驶 DiDi",
        aliases=("didi", "didi autonomous driving", "滴滴", "滴滴自动驾驶"),
        careers_url="https://talent.didiglobal.com/",
        confirmed_by="not confirmed by title: script-built page (2026-11-03)",
        ats=OWN_PAGE_ATS,
        reason="the employer's careers site is a script-built app with encrypted traffic and no list this index can read",
        reason_zh="雇主招聘站是脚本渲染的网页应用，数据加密传输，没有我们能读的岗位列表",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser; the page builds its list with scripts.",
        portal_view_zh="还没用浏览器核过；页面用脚本生成岗位列表",
    ),
    NotIndexedEmployer(
        id="meituan", name="美团 Meituan",
        aliases=("meituan", "美团", "美团无人车", "美团无人机"),
        careers_url="https://zhaopin.meituan.com/web/home",
        confirmed_by="not confirmed by title: script-built page (2026-11-03)",
        ats=OWN_PAGE_ATS,
        reason="the employer's careers site is a script-built app with no list this index can read",
        reason_zh="雇主招聘站是脚本渲染的网页应用，没有我们能读的岗位列表",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="autonomous_driving", last_checked="2026-11-03",
        portal_view="Not checked in a browser; the page builds its list with scripts.",
        portal_view_zh="还没用浏览器核过；页面用脚本生成岗位列表",
    ),
    NotIndexedEmployer(
        id="deepmind", name="Google DeepMind",
        aliases=("deepmind", "google deepmind"),
        careers_url="https://www.google.com/about/careers/applications/jobs/results?company=DeepMind",
        confirmed_by="not confirmed by title: deepmind.google/careers links here; the old Greenhouse board answers 404 (2026-11-03)",
        ats=GOOGLE_CAREERS_ATS,
        reason="the employer posts on Google Careers, which is not a system this index reads; its old Greenhouse board is gone",
        reason_zh="岗位放在 Google Careers 上，不是我们读的系统；原来的 Greenhouse 板已关",
        employer_opt_in=dict(OWN_PAGE_OPT_IN),
        sector="ai_infra", last_checked="2026-11-03",
        portal_view="In a browser, without logging in: the job list on Google Careers.",
        portal_view_zh="浏览器打开、不登录：能看 Google Careers 上的岗位列表",
    ),
    # A former employer. Dated facts only; no opt-in because there is nobody to opt in.
    NotIndexedEmployer(
        id="haomo", name="毫末智行 HAOMO.AI",
        aliases=("haomo", "haomo.ai", "haomo ai", "毫末智行", "毫末"),
        careers_url=None,
        confirmed_by="not applicable: the company has ceased operations",
        ats=CEASED_ATS,
        reason=(
            "the company has ceased operations: a work-stoppage notice went out on 2025-11-29 "
            "(reported by 腾讯新闻 and 新浪科技), its Moka careers portal was retired by "
            "2026-09-02, and haomo.ai redirected to an unrelated site by 2026-10-08; there is "
            "nothing to index"
        ),
        reason_zh="公司已停止运营（2025-11-29 停工通知，媒体公开报道；Moka 招聘门户 2026-09-02 已关停，官网域名 2026-10 已易主）",
        employer_opt_in={},
        sector="autonomous_driving", last_checked="2026-10-08",
    ),
    # 2026-11-30 (reports/159): the Hong Kong finance pilot's three Workday boards that never
    # made it into the public snapshot. The URLs are the boards the seed list read on 11-17.
    NotIndexedEmployer(
        id="citi-hk", name="Citi 花旗",
        aliases=("citi", "citibank", "citigroup", "花旗", "花旗银行", "花旗銀行"),
        careers_url="https://citi.wd5.myworkdayjobs.com/2",
        confirmed_by="read by the seed list on 2026-11-17; weekly reads refused on 11-17, 11-23 and 11-30",
        ats=WORKDAY_REFUSED_ATS, reason=WORKDAY_REFUSED_REASON, reason_zh=WORKDAY_REFUSED_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector="finance", last_checked="2026-11-30",
        portal_view=WORKDAY_REFUSED_VIEW, portal_view_zh=WORKDAY_REFUSED_VIEW_ZH,
    ),
    NotIndexedEmployer(
        id="barclays-hk", name="Barclays 巴克莱",
        aliases=("barclays", "巴克莱", "巴克萊"),
        careers_url="https://barclays.wd3.myworkdayjobs.com/External_Career_Site_Barclays",
        confirmed_by="read by the seed list on 2026-11-17; weekly reads refused on 11-17, 11-23 and 11-30",
        ats=WORKDAY_REFUSED_ATS, reason=WORKDAY_REFUSED_REASON, reason_zh=WORKDAY_REFUSED_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector="finance", last_checked="2026-11-30",
        portal_view=WORKDAY_REFUSED_VIEW, portal_view_zh=WORKDAY_REFUSED_VIEW_ZH,
    ),
    NotIndexedEmployer(
        id="fidelity-intl-hk", name="Fidelity International 富达国际",
        aliases=("fidelity international", "fidelity", "富达", "富達", "富达国际", "富達國際"),
        careers_url="https://fil.wd3.myworkdayjobs.com/001",
        confirmed_by="read by the seed list on 2026-11-17; weekly reads refused on 11-17, 11-23 and 11-30",
        ats=WORKDAY_REFUSED_ATS, reason=WORKDAY_REFUSED_REASON, reason_zh=WORKDAY_REFUSED_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector="finance", last_checked="2026-11-30",
        portal_view=WORKDAY_REFUSED_VIEW, portal_view_zh=WORKDAY_REFUSED_VIEW_ZH,
    ),
    # 2026-12-14 (reports/172): out of the seed list the same day. The id is the indexed
    # company's id on purpose: its row keeps the postings read up to 2026-12-07 and
    # get_company_info quotes this reason beside them (service._no_longer_read).
    NotIndexedEmployer(
        id="nvidia", name="NVIDIA 英伟达",
        aliases=("nvidia", "英伟达", "輝達", "辉达"),
        careers_url="https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite",
        confirmed_by="read by the seed list on 2026-11-03; weekly reads cut short from 11-17 and refused whole on 12-08 and 12-14",
        ats=WORKDAY_REFUSED_ATS, reason=NVIDIA_REFUSED_REASON, reason_zh=NVIDIA_REFUSED_REASON_ZH,
        employer_opt_in=dict(OWN_PAGE_OPT_IN), sector="ai_infra", last_checked="2026-12-14",
        portal_view=WORKDAY_REFUSED_VIEW, portal_view_zh=WORKDAY_REFUSED_VIEW_ZH,
    ),
    # 2026-12-28 (reports/177): the four employers on Rippling, under the indexed companies'
    # own ids, as with NVIDIA above.
    *(
        NotIndexedEmployer(
            id=cid, name=name, aliases=aliases,
            careers_url=f"https://ats.rippling.com/{slug}/jobs",
            confirmed_by="read by the seed list from 2026-10-30; refused with HTTP 403 on 12-21, 12-22 and 12-28",
            ats=RIPPLING_REFUSED_ATS, reason=RIPPLING_REFUSED_REASON, reason_zh=RIPPLING_REFUSED_REASON_ZH,
            employer_opt_in=dict(OWN_PAGE_OPT_IN), sector=sector, last_checked="2026-12-28",
            portal_view=RIPPLING_REFUSED_VIEW, portal_view_zh=RIPPLING_REFUSED_VIEW_ZH,
        )
        for cid, name, aliases, slug, sector in (
            ("forterra", "Forterra", ("forterra",), "forterra", "autonomous_driving"),
            ("foundation-robotics", "Foundation Robotics", ("foundation robotics", "foundation-robotics"), "foundation-robotics", "embodied_ai"),
            ("mytra", "Mytra", ("mytra",), "mytra", "embodied_ai"),
            ("bonsai-robotics", "Bonsai Robotics", ("bonsai robotics", "bonsai-robotics"), "bonsairoboticsmain", "embodied_ai"),
        )
    ),
    # The two domestic deep tech censuses (reports/176, reports/179): what they could not read.
    _census_feishu('transfertech', '迁移科技 Transfer Tech', ('transfer tech', '迁移科技'), 'https://transfer.jobs.feishu.cn/index/', 'embodied_ai', '2026-12-27'),
    _census_feishu('asensing', '导远科技 Asensing', ('asensing', '导远电子', '导远科技'), 'https://asensing.jobs.feishu.cn/index', 'autonomous_driving', '2026-12-27'),
    _census_feishu('avatr', '阿维塔 AVATR', ('avatr', '阿维塔科技', '阿维塔'), 'https://xcn5vbnquq58.jobs.feishu.cn/index', 'autonomous_driving', '2026-12-27'),
    _census_feishu('landspace', '蓝箭航天 LandSpace', ('landspace', '蓝箭航天'), 'https://uq1h428xyc.jobs.feishu.cn/index', 'aerospace', '2026-12-27'),
    _census_feishu('autel-robotics', '道通智能 Autel Robotics', ('autel robotics', '道通智能'), 'https://iwpirwbutbu.jobs.feishu.cn/index', 'aerospace', '2026-12-27'),
    _census_feishu('01ai', '零一万物 01.AI', ('01.ai', 'lingyiwanwu', '零一万物'), 'https://01ai.jobs.feishu.cn/index/', 'ai_infra', '2026-12-27'),
    _census_feishu('mobvoi', '出门问问 Mobvoi', ('mobvoi', '出门问问'), 'https://mobvoi.jobs.feishu.cn/index/', 'ai_infra', '2026-12-27'),
    _census_feishu('dptech', '深势科技 DP Technology', ('dp technology', '深势科技'), 'https://dptechnology.jobs.feishu.cn/index', 'ai_infra', '2026-12-27'),
    _census_feishu('insta360', '影石创新 Insta360', ('insta360', '影石', '影石创新'), 'https://arashivision.jobs.feishu.cn/socialENG', 'ai_infra', '2026-12-27'),
    _census_feishu('agilex', '松灵机器人 AgileX Robotics', ('agilex robotics', '松灵', '松灵机器人'), 'https://mammotion.jobs.feishu.cn/AgileX_campus_recruitment', 'embodied_ai', '2026-12-29'),
    _census_feishu('thundersoft', '中科创达 ThunderSoft', ('thundersoft', '中科创达'), 'https://thundersoft.jobs.feishu.cn/index', 'autonomous_driving', '2026-12-29'),
    _census_feishu('neolix', '新石器无人车 Neolix', ('neolix', '新石器', '新石器无人车'), 'https://r3c0qt6yjw.jobs.feishu.cn/neolix/', 'autonomous_driving', '2026-12-29'),
    _census_dayee('goertek', '歌尔股份 Goertek', ('goertek', '歌尔', '歌尔股份'), 'https://wecruit.hotjob.cn/SU63c504500dcad47488051f3c/pb/social.html', 'autonomous_driving', '2026-12-29'),
    _census_dayee('huayou', '华友钴业 Huayou Cobalt', ('huayou cobalt', '华友钴业'), 'https://wecruit.hotjob.cn/SU6454b39dbef57c46af0e7d3b/pb/index.html', 'battery', '2026-12-29'),
    _census_dayee('eve-energy', '亿纬锂能 EVE Energy', ('eve energy', '亿纬', '亿纬锂能'), 'https://wecruit.hotjob.cn/SU630487ca0dcad45aa7768a79/pb/social.html', 'battery', '2026-12-27'),
    _census_dayee('gwm', '长城汽车 Great Wall Motor', ('great wall motor', 'great wall motors', '长城汽车'), 'https://zhaopin.gwm.cn/', 'autonomous_driving', '2026-12-27'),
    _census_beisen_legacy('smic', '中芯国际 SMIC', ('smic', '中芯国际'), 'https://smics.zhiye.com/social', 'semiconductors', '2026-12-27'),
    _census_beisen_legacy('eswin', '奕斯伟 ESWIN', ('eswin', '奕斯伟'), 'https://eswin.zhiye.com/socialXpfa', 'semiconductors', '2026-12-27'),
    _census_beisen_legacy('medbot', '微创机器人 MicroPort MedBot', ('microport medbot', '微创机器人'), 'https://medbot.zhiye.com/Social', 'embodied_ai', '2026-12-29'),
    _census_beisen_legacy('avic-uas', '中航无人机 AVIC UAS', ('avic uas', '中航无人机'), 'https://avicuas.zhiye.com/', 'aerospace', '2026-12-29'),
    _census_beisen_legacy('uii', '联影智能 United Imaging Intelligence', ('united imaging intelligence', '联影智能'), 'https://uii-ai.zhiye.com/social/jobs', 'ai_infra', '2026-12-29'),
    _census_beisen_own_domain('orbbec', '奥比中光 Orbbec', ('orbbec', '奥比中光'), 'https://job.orbbec.com.cn/', 'embodied_ai', '2026-12-27'),
    _census_beisen_own_domain('arcsoft', '虹软科技 ArcSoft', ('arcsoft', '虹软', '虹软科技'), 'https://career.arcsoft.com.cn/social/jobs', 'ai_infra', '2026-12-27'),
    _census_platforms('ingenic', '北京君正 Ingenic', ('ingenic', '北京君正'), 'https://www.ingenic.com.cn', 'semiconductors', '2026-12-29', 'Zhaopin, BOSS Zhipin and 51job', '智联招聘、BOSS直聘、前程无忧'),
    _census_platforms('jcet', '长电科技 JCET', ('jcet', '长电科技'), 'https://www.jcetglobal.com', 'semiconductors', '2026-12-29', 'LinkedIn', '领英职场'),
    _census_platforms('asr-micro', '翱捷科技 ASR Microelectronics', ('asr microelectronics', '翱捷科技'), 'https://www.asrmicro.com', 'semiconductors', '2026-12-29', '51job', '前程无忧'),
    _census_platforms('aubo', '遨博智能 AUBO', ('aubo', '遨博', '遨博智能'), 'https://www.aubo-robotics.cn', 'embodied_ai', '2026-12-29', 'Liepin', '猎聘'),
    _census_platforms('elite-robots', '艾利特机器人 Elite Robots', ('elite robots', '艾利特', '艾利特机器人'), 'https://www.elibot.com', 'embodied_ai', '2026-12-29', 'Liepin', '猎聘'),
    _census_platforms('gdu', '普宙科技 GDU', ('gdu', '普宙', '普宙科技'), 'https://www.gdu-tech.com', 'aerospace', '2026-12-29', 'BOSS Zhipin', 'BOSS直聘'),
    _census_platforms('commsat', '九天微星 Commsat', ('commsat', '九天微星'), 'https://www.commsat.cn', 'aerospace', '2026-12-29', 'Zhaopin and Liepin', '智联招聘、猎聘'),
    _census_platforms('guodian-gaoke', '国电高科 Guodian Gaoke', ('guodian gaoke', '国电高科'), 'https://www.guodiangaoke.com', 'aerospace', '2026-12-29', 'Zhaopin and BOSS Zhipin', '智联招聘、BOSS直聘'),
    _census_platforms('tuopu', '拓普集团 Tuopu', ('tuopu', '拓普', '拓普集团'), 'https://www.tuopu.com', 'embodied_ai', '2026-12-27', 'Zhaopin', '智联招聘'),
    _census_site_refused('enflame', '燧原科技 Enflame', ('enflame', '燧原', '燧原科技'), None, 'semiconductors', '2026-12-27', 'HTTP 403'),
    _census_site_refused('shuanghuan', '双环传动 Shuanghuan Driveline', ('shuanghuan driveline', '双环传动'), None, 'embodied_ai', '2026-12-27', 'HTTP 420'),
    _census_site_refused('sanhua', '三花智控 Sanhua', ('sanhua', '三花', '三花智控'), None, 'embodied_ai', '2026-12-27', 'HTTP 420'),
    _census_site_refused('zd-leader', '中大力德 ZD Leader', ('zd leader', '中大力德'), None, 'embodied_ai', '2026-12-27', 'HTTP 403'),
    _census_site_refused('liangdao', '亮道智能 LiangDao', ('liangdao', '亮道智能'), None, 'autonomous_driving', '2026-12-27', 'HTTP 403'),
    _census_site_refused('desay-sv', '德赛西威 Desay SV', ('desay sv', 'desay', '德赛西威'), None, 'autonomous_driving', '2026-12-27', 'HTTP 403'),
    _census_site_refused('hirain', '经纬恒润 HiRain', ('hirain', '经纬恒润'), None, 'autonomous_driving', '2026-12-27', 'HTTP 403'),
    _census_site_refused('everbright-photonics', '长光华芯 Everbright Photonics', ('everbright photonics', '长光华芯'), None, 'autonomous_driving', '2026-12-27', 'HTTP 403'),
    _census_site_refused('calb', '中创新航 CALB', ('calb', '中创新航'), None, 'battery', '2026-12-27', 'HTTP 403'),
    _census_site_refused('amlogic', '晶晨半导体 Amlogic', ('amlogic', '晶晨', '晶晨半导体'), None, 'semiconductors', '2026-12-29', 'HTTP 405'),
    _census_site_refused('skyverse', '中科飞测 Skyverse', ('skyverse', '中科飞测'), None, 'semiconductors', '2026-12-29', 'HTTP 418'),
    _census_site_refused('primarius', '概伦电子 Primarius', ('primarius', '概伦电子'), None, 'semiconductors', '2026-12-29', 'HTTP 403'),
    _census_site_refused('tfme', '通富微电 TFME', ('tfme', '通富微电'), None, 'semiconductors', '2026-12-29', 'HTTP 403'),
    _census_site_refused('fudan-micro', '复旦微电子 Fudan Microelectronics', ('fudan microelectronics', '复旦微', '复旦微电子'), None, 'semiconductors', '2026-12-29', 'HTTP 420'),
    _census_site_refused('step-electric', '新时达 STEP', ('step electric', '新时达'), None, 'embodied_ai', '2026-12-29', 'HTTP 403'),
    _census_site_refused('standard-robots', '斯坦德机器人 Standard Robots', ('standard robots', '斯坦德', '斯坦德机器人'), None, 'embodied_ai', '2026-12-29', 'HTTP 403'),
    _census_site_refused('youibot', '优艾智合 Youibot', ('youibot', '优艾智合'), None, 'embodied_ai', '2026-12-29', 'a bot-check page'),
    _census_site_refused('foryou', '华阳集团 Foryou', ('foryou group', '华阳', '华阳集团'), None, 'autonomous_driving', '2026-12-29', 'HTTP 403'),
    _census_site_refused('zelos', '九识智能 Zelos', ('zelos', '九识', '九识智能'), None, 'autonomous_driving', '2026-12-29', 'HTTP 429'),
    _census_site_refused('capchem', '新宙邦 Capchem', ('capchem', '新宙邦'), None, 'battery', '2026-12-29', 'HTTP 403'),
    _census_site_refused('infervision', '推想医疗 Infervision', ('infervision', '推想', '推想医疗'), None, 'ai_infra', '2026-12-29', 'HTTP 403'),
    _census_site_refused('caxa', '数码大方 CAXA', ('caxa', '数码大方'), None, 'ai_infra', '2026-12-29', 'HTTP 405'),
)

@dataclass(frozen=True)
class SecondPortal:
    """An employer this index DOES read, that also lists postings on a portal it cannot.
    Kept apart from NOT_INDEXED on purpose: calling it "not indexed" would be false, and
    its id would collide with the indexed company's. get_company_info and list_portals
    show the second portal next to what the index holds."""
    company_id: str               # the indexed company's id
    name: str
    careers_url: str
    confirmed_by: str
    last_checked: str
    sector: str
    note: str
    note_zh: str
    ats: str = FEISHU_ATS

    @property
    def visible_without_login(self) -> str | None:
        return PORTAL_VIEW.get(self.ats)

    @property
    def visible_without_login_zh(self) -> str | None:
        return PORTAL_VIEW_ZH.get(self.ats)

    def as_dict(self) -> dict:
        return {
            "company_id": self.company_id,
            "name": self.name,
            "careers_url": self.careers_url,
            "ats": self.ats,
            "sector": self.sector,
            "note": self.note,
            "note_zh": self.note_zh,
            "visible_without_login": self.visible_without_login,
            "visible_without_login_zh": self.visible_without_login_zh,
            "last_checked": self.last_checked,
        }


SECOND_PORTALS: tuple[SecondPortal, ...] = (
    # 2026-10-15, the maintainer's local session (reports/081): opened in a browser without
    # logging in, robots.txt absent, "开启新的工作（19）" with full descriptions, no dates.
    SecondPortal(
        company_id="robotera", name="星动纪元 Robot Era",
        careers_url="https://k0fqxcszc9.jobs.feishu.cn/index",
        confirmed_by="opened in a browser without logging in on 2026-10-15: 19 postings listed under the employer's name",
        last_checked="2026-10-15", sector="embodied_ai",
        note=("The index reads this employer's Moka board; it also lists postings on a Feishu "
              "portal this index cannot read (19 on 2026-10-15). Postings that are only there are "
              "not in search results."),
        note_zh="索引读的是它的 Moka 招聘页；它另有一个飞书招聘门户（2026-10-15 列着 19 条），我们读不了，只在那里的岗位搜不到",
    ),
)
_SECOND_BY_COMPANY: dict[str, list[SecondPortal]] = {}
for _p in SECOND_PORTALS:
    _SECOND_BY_COMPANY.setdefault(_p.company_id, []).append(_p)


def second_portals_for(company_id: str) -> list[SecondPortal]:
    return list(_SECOND_BY_COMPANY.get(company_id, ()))


def second_portals(sector: str | None = None) -> list[SecondPortal]:
    out = [p for p in SECOND_PORTALS if sector is None or p.sector == sector]
    return sorted(out, key=lambda p: (SECTORS.index(p.sector) if p.sector in SECTORS else 99, p.name.casefold()))


_BY_ID = {e.id: e for e in NOT_INDEXED}


def _fold(s: str) -> str:
    return " ".join((s or "").casefold().split())


def lookup(query: str) -> list[NotIndexedEmployer]:
    """Resolve what a caller typed against the registry, the way resolve_company does.

    Exact hits on id / name / alias win outright. Otherwise a caseless substring of the
    query inside a name or alias, or of an alias inside the query ("Momenta 招聘"), so a
    seeker who types either half of a bilingual name still lands. Single characters are
    never matched: "a" is not a company. The alias-inside-query direction needs an alias
    of at least three characters: the two-character short forms ("小马", "千寻") still
    hit exactly, but "千寻位置" and "小马拉车" are other companies, not questions about
    these ones. A Latin alias inside the query must also sit on word boundaries: "nio"
    is inside "senior" and "union", and neither is a question about NIO.
    """
    q = _fold(query)
    if len(q) < 2:
        return []
    exact = [
        e for e in NOT_INDEXED
        if q == e.id or q == _fold(e.name) or any(q == _fold(a) for a in e.aliases)
    ]
    if exact:
        return exact
    out: list[NotIndexedEmployer] = []
    for e in NOT_INDEXED:
        names = [e.id, _fold(e.name), *(_fold(a) for a in e.aliases)]
        if any(q in n for n in names) or any(len(n) >= 3 and _inside(n, q) for n in names):
            out.append(e)
    return out


def _inside(alias: str, query: str) -> bool:
    """`alias` occurs in `query`; on word boundaries when the alias is Latin text."""
    if alias.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", query) is not None
    return alias in query


def by_id(employer_id: str) -> NotIndexedEmployer | None:
    return _BY_ID.get((employer_id or "").strip().casefold())


def parse_sector(text: str | None) -> str | None:
    """What a seeker typed ("具身", "AV", "embodied_ai") to one of SECTORS; None for no filter.
    Raises ValueError for words that name no sector this index covers."""
    if text is None or not str(text).strip():
        return None
    t = _fold(str(text))
    for sector, aliases in SECTOR_ALIASES.items():
        if t == sector or t in (_fold(a) for a in aliases):
            return sector
    raise ValueError(text)


def portals(sector: str | None = None) -> list[NotIndexedEmployer]:
    """The link directory: employers in our sectors whose postings this index cannot read,
    each with its own careers portal. A company that has ceased operations is left out (its
    entry stays for lookups, so a seeker who names it still hears what happened), and so is
    any entry without a confirmed URL. Sorted by sector, then name."""
    out = [e for e in NOT_INDEXED if e.careers_url and not e.ceased and (sector is None or e.sector == sector)]
    return sorted(out, key=lambda e: (SECTORS.index(e.sector) if e.sector in SECTORS else 99, e.name.casefold()))
