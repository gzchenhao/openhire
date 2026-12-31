"""Service layer — the pure logic behind the five MCP tools.

Kept transport-agnostic (plain functions over a SQLAlchemy Session) so it is unit-tested
directly and reused by both the MCP server and the CLI. The MCP tool wrappers in
mcp_server.py are thin.

Protocol contracts (README §MCP 工具契约):
  search_jobs      → JobPosting[] (hard filter + fixed ranking only; each has the 5 fields)
  get_company_info → aggregate trust signals only, never individual candidate data
  watch_intent     → { watch_id, status } from anonymous fingerprint + filters (no PII)
  check_watches    → new matches since last notification (client-pull; stdio has no push)
  apply            → { delivered_via, receipt_id, resume_transmitted: false } — refuses résumés
"""

from __future__ import annotations

import datetime as dt
import difflib
import functools
import hashlib
import json
import re
import secrets
from typing import Any, Callable, Iterator

from sqlalchemy import Text, delete, case, func, literal_column, null, or_, select, type_coerce
from sqlalchemy.orm import Session

from .db import Application, Company, Job, Watch
from .errors import OpenHireError
from .ats import apply_url_is_trusted
from .pipeline import text_rules
from .pipeline.ghost_score import ghost_reason
from .pipeline.hashing import TEXT_NOT_KEPT
from .seed.claims import employer_correction
from .seed import not_indexed
from .pipeline.extract import (
    ROLE_FAMILIES, SENIORITY_ALIASES, SENIORITY_LEVELS, classify_role_family_heuristic,
    expand_seniority, requirements_from_text, seniority_from_title,
)
from .pipeline.ranking import freshness, match_quality, rank_score

DELIVERED_VIA = "employer_site"  # v0.1 always the employer's own channel

# Most rows one call will return. Asking for more has always returned this many and said
# nothing about it, so a reviewer pulled `company=XPeng limit=200`, got 100 of 198, and
# concluded the index held 100 XPeng jobs. A later skill search then surfaced two XPeng
# roles that were "not in the full list" — which reads as a consistency bug and is really
# the same silent cut. `offset` reaches the rest; nothing told them to page. Public so the
# CLI and the MCP boundary can say when it bit, without changing search_jobs' return type.
MAX_PAGE_SIZE = 100

# --- remote scope classification (protocol truthfulness) ----------------------
# "remote" alone hides whether a role is open worldwide or geo-fenced. We classify the
# ATS location text into a coarse, honest bucket + surface the matched regions. Heuristic
# and best-effort: only an explicit worldwide / global / anywhere → worldwide (a bare
# "Remote" → unknown, 2026-10-31); a named macro-region →
# region_locked; a named single country → country_locked.
_REGION_TOKENS = {
    "emea": "EMEA", "apac": "APAC", "americas": "Americas", "latam": "LATAM",
    "europe": "Europe", "north america": "North America", "asia": "Asia",
    "eu": "EU", "ap": "APAC",
}
# Short codes are matched on word boundaries: a plain substring "us" fired on "Austin",
# "campus" and "business", and "Remote, U.S" (no trailing period) matched nothing at all
# and fell through to "worldwide", which told a reader in Guangzhou that a US-only role
# was open to them.
_COUNTRY_PATTERNS = (
    (re.compile(r"(?<![a-z])(united states|u\.s\.?a?\.?|usa|us)(?![a-z])"), "US"),
    (re.compile(r"(?<![a-z])(united kingdom|u\.k\.?|uk)(?![a-z])"), "UK"),
)
_COUNTRY_TOKENS = {
    "canada": "Canada", "germany": "Germany",
    "india": "India", "france": "France", "ireland": "Ireland", "australia": "Australia",
    "spain": "Spain", "poland": "Poland", "netherlands": "Netherlands", "brazil": "Brazil",
    "singapore": "Singapore", "japan": "Japan", "israel": "Israel", "mexico": "Mexico",
}
_WORLDWIDE_TOKENS = ("worldwide", "global", "anywhere", "any location")


# A location of just "Remote" says nothing about who may apply, but the description often does:
# "All of our roles are U.S.-based. Applicants must have current authorization to work in the
# United States." (Agility Robotics; persona run 2026-11-02 told a Hong Kong reader it was
# unclear). Only these plain US-only statements are read; anything else stays unknown.
_US_ONLY = re.compile(
    r"\broles? (?:are|is) u\.?s\.?[- ]based\b|\bu\.?s\.?[- ]based (?:role|position|remote)\b"
    r"|authori[sz](?:ation|ed) to work in the (?:usa|u\.s\.a?\.?|us|united states)\b"
    r"|must (?:be )?(?:located|reside|live|based) in the (?:u\.s\.|us|united states)\b"
    r"|remote within the (?:u\.s\.|us|united states)\b|\b(?:us|u\.s\.)[- ]only\b", re.I)


def classify_remote(remote_policy: str | None, location: str | None,
                    description: str | None = None) -> tuple[str | None, list[str]]:
    """Return (remote_scope, eligible_regions) for a posting. Non-remote → (None, [])."""
    if remote_policy != "remote":
        return None, []
    scope, regions = _classify_remote_location(location)
    if scope == "unknown" and description and _US_ONLY.search(description):
        return "country_locked", ["US"]
    return scope, regions


def _classify_remote_location(location: str | None) -> tuple[str, list[str]]:
    loc = (location or "").lower()
    if any(t in loc for t in _WORLDWIDE_TOKENS):
        return "worldwide", []
    # A bare "Remote" (or no location at all) does not say who may apply: most US employers
    # mean remote within the US. A reader in Hong Kong took it as open to them (persona run
    # 2026-10-30, Agility and Path Robotics), so only a posting that says worldwide is.
    if not loc.strip() or loc.strip() in ("remote", "fully remote"):
        return "unknown", []
    regions = sorted({label for tok, label in _REGION_TOKENS.items() if tok in loc})
    if regions:
        return "region_locked", regions
    countries = {label for tok, label in _COUNTRY_TOKENS.items() if tok in loc}
    countries |= {label for pat, label in _COUNTRY_PATTERNS if pat.search(loc)}
    if countries:
        return "country_locked", sorted(countries)
    # Remote with a qualifier we could not read ("Remote - Ann Arbor, MI"). Saying
    # "worldwide" here asserted something the text never said; say we do not know.
    return "unknown", []

# Keys / markers that would indicate someone is trying to push a résumé/PII through.
_RESUME_KEYS = {
    "resume", "cv", "resume_text", "resume_content", "file", "attachment",
    "document", "cover_letter", "profile", "pii", "email", "phone", "name",
    "first_name", "last_name", "linkedin", "portfolio",
}
_MAX_ID_LEN = 200  # a real job_id/fingerprint is short; long text ⇒ crammed content
# Below this a fingerprint is flagged as short (never refused: older clients send "#a3f9").
MIN_FINGERPRINT_LEN = 8


def _now(now: dt.datetime | None) -> dt.datetime:
    return now or dt.datetime.now(dt.timezone.utc)


def _aware(d: dt.datetime | None) -> dt.datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


# --- salary period normalisation ----------------------------------------------
# `--min-salary` is an annual floor. Chinese portals publish 月薪, so a 25K-50K 元/月 role
# is stored as 25000–50000 with salary_period='monthly'. Comparing that raw against an
# annual floor would silently drop every Chinese job, so comparisons annualise (×12).
# Storage is untouched: what the employer published is what we show.
MONTHS_PER_YEAR = 12


def _annualised(column):
    """SQL expression: the column's value expressed as an annual figure."""
    return case((Job.salary_period == "monthly", column * MONTHS_PER_YEAR), else_=column)


def annualise(value: int | None, period: str | None) -> int | None:
    """Python-side twin of `_annualised`, for callers comparing a single job."""
    if value is None:
        return None
    return value * MONTHS_PER_YEAR if period == "monthly" else value




# --- skill vocabulary ---------------------------------------------------------
# The LLM extractor emits free-form tags and nothing ever normalised them, so the same
# skill lives under several spellings: "autonomous driving" (54 rows) alongside
# "autonomous-driving" (81) and "autonomous_driving" (1). Measured 2026-09-20 over the
# live index: 1,263 groups differ ONLY by hyphen / space / underscore, covering 2,805
# distinct tags and 13,116 row-occurrences. Searching the commonest spelling of
# "autonomous driving" missed 40% of the rows that have it; "data analysis" missed 58%.
#
# A reviewer read that as "OpenHire has no autonomous-driving coverage at XPeng". The
# coverage was there; the query could not reach it.
#
# Matching therefore compares separator-insensitively. Storage keeps the employer's and
# the extractor's own spelling: this is a read-time equivalence, not a rewrite, so a real
# vocabulary pass later (report 028) can change the canonical form without a migration.
# Defined next to match_quality so the filter and the score can never drift apart.
from .pipeline.ranking import expand_skill, normalize_skill  # noqa: E402  (placed with its explanation)
from .pipeline.extract import seniority_basis, seniority_for  # noqa: E402
from .pipeline.extract import _HYBRID_TEXT  # noqa: E402


def effective_remote(policy: str | None, location: str | None, description: str | None) -> str:
    """The workplace the employer's own words name, read at answer time. An on-site field loses
    to a location saying Remote-Friendly (Anthropic, persona night 2026-11-21: eleven rows read as
    office-only) and to a description stating a hybrid policy (persona night 2026-11-19)."""
    policy = policy or "unknown"
    if policy in ("onsite", "unknown"):
        if location and re.search(r"\bremote\b", location, re.I):
            return "remote"
        if description and _HYBRID_TEXT.search(description):
            return "hybrid"
    return policy
from .pipeline.extract import _SEN_FUNCTION_MANAGER as _FUNCTION_MANAGER_TITLE  # noqa: E402
from .pipeline.extract import SEN_FUNCTION_MANAGER_ZH as _FUNCTION_MANAGER_ZH  # noqa: E402


def effective_role_family(stored: str | None, title: str | None) -> str | None:
    """The stored family, except an "hr" whose title is a marketing job: the classifier filed
    "Senior Marketing Manager, Recruiting Events" under hr, and three persona nights in a row
    showed it to recruiters (2026-11-04 to 11-06)."""
    rf = (stored or "").lower() or None
    if rf == "hr" and title and re.search(r"(?<![a-z])marketing(?![a-z])|市场营销|市场推广", title, re.I):
        return "marketing"
    return rf
# Program / product / project managers run a thing, not a team: no "ask whether it leads people"
# item for them (persona test, 2026-11-05: a Policy Program Manager was flagged).

# A title that names no level but a text asking for this many years is not the junior end
# (persona test, 2026-11-03: a 3-year SLAM role passed a new graduate's intern / junior /
# unknown filter because its title said nothing).
EXPERIENCED_YEARS = 3


# --- salary plausibility ------------------------------------------------------
# What the employer published is what we show, EXCEPT where the ATS published a number
# that cannot mean what its own period field says it means. Three shapes, all measured in
# the live index on 2026-09-20:
#
#   * `salary_min = 0` (90 live rows, e.g. Cloudflare 0–292,000 USD "annual"). Zero is the
#     ATS spelling of "not specified", and publishing it as a floor says the job pays from
#     nothing.
#   * An "annual" range that is plainly an hourly rate (Dexterity Materials Handler
#     22–27 USD "annual"). We were telling an agent the job pays $27 a year.
#   * A pair whose two halves are in different units (Fivetran BDR 15–103,259).
#
# In every case the honest output is the one we already use for `updated_at`: say we do not
# know, rather than publish a number we cannot stand behind. Storage is untouched; this is
# a read-time judgement, so a re-crawl or a better parser can change it without a migration.
ANNUAL_FLOOR = 5000     # below this an "annual" figure is an hourly/daily rate
MONTHLY_FLOOR = 500     # same idea for monthly-quoted pay (Chinese portals)
MAX_RANGE_RATIO = 200   # min and max this far apart are not the same unit


def usable_salary(
    lo: int | None, hi: int | None, period: str | None
) -> tuple[int | None, int | None, str | None]:
    """Return (min, max, note) with anything we cannot stand behind removed."""
    floor = MONTHLY_FLOOR if period == "monthly" else ANNUAL_FLOOR
    top = hi if hi is not None else lo
    if top is not None and top < floor:
        # The whole pair is in the wrong unit; neither number means what it claims.
        return None, None, "ats_range_below_plausible_floor"
    note = None
    if lo == 0:
        lo, note = None, "ats_reported_zero_minimum"
    elif lo and hi and hi / lo > MAX_RANGE_RATIO:
        lo, note = None, "ats_min_and_max_in_different_units"
    return lo, hi, note



def _salary_is_usable():
    """SQL twin of `usable_salary`'s floor test, so a filter and the payload agree.

    Without this, `require_stated_salary` returns rows whose published salary we then blank
    out, which is the worst of both: the caller asked to see only stated pay and got a row
    with none.
    """
    top = func.coalesce(Job.salary_max, Job.salary_min)
    return case(
        (Job.salary_period == "monthly", top >= MONTHLY_FLOOR),
        else_=top >= ANNUAL_FLOOR,
    )

# --- location aliases ---------------------------------------------------------
# The ATS location text is whatever the employer typed, and Chinese employers type it
# three ways: "北京市", "广东·天河区" (province plus district, city omitted), and "Beijing".
# A plain substring on 广州 found nothing while 天河区 found 136 rows, and "Beijing" reached
# three MongoDB rows in English and none of the 185 rows spelled 北京市. Each row below is
# one place under every spelling a seeker or an employer uses for it. Matching is an OR of
# caseless substrings over the whole group when the query IS one of its members; any other
# query stays the plain substring it always was, so "Mountain View" still works.
_LOCATION_GROUPS: tuple[tuple[str, ...], ...] = (
    ("广州", "guangzhou", "广州市", "天河区", "番禺区", "黄埔区", "南沙区", "海珠区", "越秀区", "白云区"),
    ("北京", "beijing", "北京市"),
    ("上海", "shanghai", "上海市"),
    ("深圳", "shenzhen", "深圳市", "南山区", "福田区", "龙岗区", "宝安区"),
    ("杭州", "hangzhou", "杭州市"),
    ("苏州", "suzhou", "苏州市"),
    ("南京", "nanjing", "南京市"),
    ("武汉", "wuhan", "武汉市"),
    ("成都", "chengdu", "成都市"),
    ("合肥", "hefei", "合肥市", "包河区"),
    ("remote", "远程"),
    # Round 9 (an HR persona, base Hong Kong, reports/055): "Hong Kong" reached three rows
    # spelled in English and none of the five spelled 香港·九龙区; "香港" the reverse. One
    # place, two answers. The rest are the cities the index actually carries under one
    # spelling only, so the other language reaches them too.
    # Boards also write a Hong Kong district or the airport code alone ("Sheung Wan, HKG":
    # Atoms, 2026-10-21, reports/086). English district names and traditional spellings only:
    # the simplified 九龙 / 沙田 / 大埔 are also places in Chongqing, Dongguan and Meizhou.
    ("香港", "hong kong", "hongkong", "hong kong sar", "hksar", "香港特别行政区", "hkg",
     "kowloon", "sheung wan", "sha tin", "tai po", "kwun tong", "wan chai", "tsim sha tsui",
     "causeway bay", "quarry bay", "cyberport", "九龍", "灣仔", "觀塘", "銅鑼灣", "尖沙咀", "數碼港"),
    ("澳门", "macau", "macao"),
    ("台北", "taipei"),
    ("新加坡", "singapore"),
    ("东京", "tokyo"),
    ("伦敦", "london"),
    ("慕尼黑", "munich", "münchen"),
    ("长沙", "changsha", "长沙市"),
    ("天津", "tianjin", "天津市"),
    ("重庆", "chongqing", "重庆市"),
    ("青岛", "qingdao", "青岛市"),
    ("厦门", "xiamen", "厦门市"),
    ("无锡", "wuxi", "无锡市"),
    ("东莞", "dongguan", "东莞市"),
    ("佛山", "foshan", "佛山市"),
    ("宁波", "ningbo", "宁波市"),
    ("郑州", "zhengzhou", "郑州市"),
    ("沈阳", "shenyang", "沈阳市"),
    ("常州", "changzhou", "常州市"),
    ("福州", "fuzhou", "福州市"),
    ("嘉兴", "jiaxing", "嘉兴市"),
)

# Regions a seeker names that no posting spells out: rows say "Palo Alto" or "上海市", never
# "Bay Area" or "China". A query for the region matches any of its places (persona test,
# 2026-10-30: "China" returned nothing and an assistant ran eight searches for the Bay Area).
# Plain 湾区 is left out: in Chinese it as often means the Guangdong-Hong Kong-Macao one.
_MAINLAND_GROUPS = ("广州", "北京", "上海", "深圳", "杭州", "苏州", "南京", "武汉", "成都", "合肥", "长沙", "天津",
                    "重庆", "青岛", "厦门", "无锡", "东莞", "佛山", "宁波", "郑州", "沈阳", "常州", "福州", "嘉兴")
_REGION_QUERIES: dict[str, tuple[str, ...]] = {
    **{q: ("china", "中国", "prc") for q in ("china", "中国", "全国", "中国大陆", "mainland china", "prc")},
    **{q: ("bay area", "san francisco", "palo alto", "mountain view", "sunnyvale", "san jose",
           "menlo park", "redwood city", "santa clara", "san mateo", "foster city", "burlingame",
           "south san francisco", "cupertino", "fremont", "oakland", "berkeley", "emeryville", "milpitas",
           "los altos", "san carlos", "belmont", "hayward", "san bruno")
       for q in ("bay area", "sf bay area", "san francisco bay area", "旧金山湾区", "硅谷", "silicon valley")},
}

# Abbreviations a seeker types that must never be used as a match pattern: "hk" as a
# substring is also the middle of Tashkent. They resolve to a group and are not in it.
_LOCATION_QUERY_SYNONYMS = {"hk": "香港", "sg": "新加坡"}


def location_aliases(query: str) -> list[str]:
    """Every spelling to match for a location query. Always contains the query itself."""
    q = " ".join((query or "").casefold().split())
    if not q:
        return []
    q = _LOCATION_QUERY_SYNONYMS.get(q, q)
    if q in _REGION_QUERIES:
        out = list(_REGION_QUERIES[q])
        if q in ("china", "中国", "全国", "中国大陆", "mainland china", "prc"):
            for group in _LOCATION_GROUPS:
                if group[0] in _MAINLAND_GROUPS:
                    out.extend(group)
        return list(dict.fromkeys(out))
    for group in _LOCATION_GROUPS:
        if q in {m.casefold() for m in group}:
            return list(dict.fromkeys(group))
    return [query.strip()]


def _location_clause(query: str):
    """SQL: the row's location text contains any alias of `query`, caselessly."""
    return or_(*(Job.location.ilike(f"%{alias}%") for alias in location_aliases(query)))


# --- title filter ---------------------------------------------------------------
# Skill tags and role_family describe engineering well and the rest of a company badly. An
# HR persona (reports/055) could not isolate recruiting roles at all: there is no HR family
# (they file under ops), no skill tag says "recruiter", and paging every employer at
# limit 10 missed Dobot's HRBP and Pudu's 招聘经理, which the agent then reported as
# "Chinese embodied companies post no HR roles". The title is the one field every posting
# has that names the job. An ASCII term must start a word ("hr" reaches HR, HRBP and HR
# Business Partner, not Chrome); a CJK term is a plain substring, except where a common
# compound swallows it (人事 inside 机器人事业部, "robotics business unit"). The HR family
# (role_family="hr" since 0.8.17) is the one group of synonyms we expand: a title search
# also reaches rows classified before the family existed.
_TITLE_GROUPS: tuple[tuple[str, ...], ...] = (
    ("hr", "hrbp", "human resources", "recruit", "talent acquisition", "talent partner",
     "sourcer", "people operations", "people ops", "people partner", "people lead",
     "people business partner", "head of people", "chief people", "人力", "人事", "招聘"),
)
# Only the broad words reach the whole HR group. A specific word stays in its own corner:
# an HR persona asked for "recruiting only" with title=["招聘", "Recruiter", "Talent
# Acquisition"] and got HRBP rows first, because every member expanded to every other one;
# title_exclude=["HRBP"] then expanded the same way and threw out every 招聘 title (persona
# night 2026-11-09).
_TITLE_BROAD = frozenset({"hr", "human resources", "people operations", "people ops", "人力", "人事"})
_TITLE_SUBGROUPS: tuple[tuple[str, ...], ...] = (
    ("recruit", "talent acquisition", "talent partner", "sourcer", "招聘"),
    ("hrbp", "people partner", "people business partner", "hr business partner"),
)


# Middle and back office, for the Hong Kong finance pilot (reports/151): one word a seeker
# says ("中后台", "back office") reaches the functions banks put in their titles. Only these
# umbrella words expand; "compliance" alone stays "compliance".
_BACK_OFFICE_WORDS = frozenset({"中后台", "中後台", "后台", "後台", "back office", "middle office",
                                "middle and back office", "middle/back office"})
_BACK_OFFICE: tuple[str, ...] = (
    "compliance", "risk", "operations", "finance", "financial control", "accounting", "audit", "legal",
    "counsel", "company secretar", "administration", "administrative", "executive assistant",
    "human resources", "kyc", "aml", "treasury", "regulatory", "middle office", "back office", "settlement",
    "合规", "合規", "风控", "風控", "风险", "風險", "运营", "營運", "财务", "財務", "会计", "會計", "审计", "審計",
    "法务", "法務", "法律", "行政", "人力", "人事", "清算", "结算", "結算", "中后台", "中後台",
)


def expand_title_term(term: str) -> list[str]:
    """Every spelling to match for one title term. Always contains the term itself."""
    t = " ".join((term or "").casefold().split())
    if not t:
        return []
    if t in _BACK_OFFICE_WORDS:
        return list(dict.fromkeys((t, *_BACK_OFFICE)))
    if t in _TITLE_BROAD:
        return list(_TITLE_GROUPS[0])
    for group in _TITLE_SUBGROUPS:
        if t in group:
            return list(group)
    return [t]


# CJK aliases that sit inside an unrelated compound, with what must not follow them.
_CJK_NOT_FOLLOWED_BY = {"人事": "业"}
# ... and with what must not come before them: 机器人力控 ("robot force control") is not 人力
# (persona night 2026-11-09 listed a force-control engineer as an HR role).
_CJK_NOT_PRECEDED_BY = {"人力": "机器", "人事": "机器"}


def _title_pattern(alias: str) -> re.Pattern[str]:
    if re.search(r"[^\x00-\x7f]", alias):
        tail = _CJK_NOT_FOLLOWED_BY.get(alias)
        head = _CJK_NOT_PRECEDED_BY.get(alias)
        return re.compile((f"(?<!{head})" if head else "") + re.escape(alias) + (f"(?!{tail})" if tail else ""),
                          re.IGNORECASE)
    return re.compile(r"(?<![a-z0-9])" + re.escape(alias), re.IGNORECASE)


def title_terms(title: str | list[str] | None) -> list[str]:
    """Normalise the `title` argument: one string or a list, blanks dropped."""
    if title is None:
        return []
    items = [title] if isinstance(title, str) else list(title)
    return [t for t in (" ".join(str(x).split()) for x in items) if t]


def _exclusions(terms: list[str]) -> list[str]:
    """The exclude terms as `title_excluded` looks for them in a casefolded title."""
    return [" ".join(t.casefold().split()) for t in terms if t.strip()]


def title_excluded(title: str | None, terms: list[str]) -> bool:
    """True when the title contains any exclude term, literally and caselessly.

    No synonyms and no word anchoring: an exclusion removes exactly what the user named.
    ["BP"] used to leave "销售HRBP" in (the ASCII anchor), and ["HRBP"] used to drop every
    招聘 title (the synonym group).
    """
    text = (title or "").casefold()
    return any(x in text for x in _exclusions(terms))


def _title_patterns(terms: list[str]) -> list[re.Pattern[str]]:
    """One pattern for each alias of each term, in the order `title_matches` tries them. A
    scan builds them once: built for every row, they were most of a title search's time."""
    return [_title_pattern(alias) for term in terms for alias in expand_title_term(term)]


def title_matches(title: str | None, terms: list[str]) -> bool:
    """True when the title contains any alias of ANY term (OR across terms)."""
    text = title or ""
    return any(p.search(text) for p in _title_patterns(terms))


# What people and agents call the HR family; resolved to it rather than refused.
ROLE_FAMILY_ALIASES = {
    "recruiting": "hr", "recruitment": "hr", "recruiter": "hr", "talent": "hr",
    "talent acquisition": "hr", "people": "hr", "people ops": "hr", "human resources": "hr",
    "human_resources": "hr", "招聘": "hr", "人力资源": "hr", "人事": "hr", "人力": "hr",
}


def check_role_family(role_family: str | None) -> str | None:
    """A role_family the taxonomy does not have is refused, not ignored.

    `role_family="recruiting"` used to pass straight through and return the whole index
    (Waymo engineers, on a search for HR jobs): the filter only excluded rows whose family
    was a DIFFERENT known value, and "recruiting" differed from all of them. The silent
    no-op then read as "OpenHire has no HR roles". Since 0.8.17 the taxonomy has an "hr"
    family and the names people use for it (recruiting, people, 招聘…) resolve to it; any
    other unknown value is still refused with the valid list.
    """
    rf = " ".join((role_family or "").strip().lower().split()) or None
    if rf in ROLE_FAMILY_ALIASES:
        rf = ROLE_FAMILY_ALIASES[rf]
    if rf and rf not in ROLE_FAMILIES:
        raise OpenHireError(
            "ERR_UNKNOWN_ROLE_FAMILY",
            f"role_family {role_family!r} is not a family this index uses. Valid values: "
            f"{', '.join(ROLE_FAMILIES)} (recruiting / talent / people / HRBP / 招聘 roles are "
            "'hr'). For a role no family names, filter on the title instead, e.g. "
            "title=['招聘'] or title=['finance'].",
        )
    return rf


# --- last-touched provenance --------------------------------------------------
# Vendors whose API carries a last-touched field of its own, distinct from the posting
# date (Greenhouse `updated_at` vs `first_published`, Moka `updatedAt` vs `publishedAt`).
# For these an updated_at equal to posted_at is a fact ("published, not edited since").
# Ashby and Lever expose no such field; Beisen's ChangeDate echoes PostDate on 97% of
# rows, so for it and everything else equality is read as "not reported".
TOUCH_REPORTING_VENDORS = frozenset({"greenhouse", "moka"})


def check_posted_within_days(value) -> int | None:
    """1 to 365, or None. A typo like 0 or -3 is refused rather than read as "no limit"."""
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = 0
    if not 1 <= n <= 365:
        raise OpenHireError("ERR_BAD_QUERY", f"posted_within_days must be a whole number from 1 to 365 (got {value!r}).")
    return n


def is_entry_level(title: str | None, description: str | None) -> bool:
    """Open to a new graduate: the posting says campus / intern / no experience needed, or
    its title names an intern or junior level. A posting that says nothing either way is
    left out: entry_level is the filter a 应届生 uses to stop scrolling past 5-year roles,
    and "might be" is what they already had (reports/110)."""
    level = seniority_from_title(title)
    if level in _NOT_ENTRY_TITLE_LEVELS:
        return False
    return _entry_verdict(level, requirements_from_text(title, description)["entry_level"])


_NOT_ENTRY_TITLE_LEVELS = ("lead", "manager", "director", "staff")


def _entry_verdict(title_level: str, entry: bool | None) -> bool:
    """`entry` is what the posting's text says about new graduates (True, False, or None when
    it says nothing); the title's level decides only when the text is silent."""
    if entry is not None:
        # The posting's own words win: "Associate Technician, 2+ years" is not entry level.
        return entry
    return title_level in ("intern", "junior")


def check_sector(value: str | None) -> str | None:
    """Validate a sector filter; unknown words are refused, like role_family, so "robtics" never
    reads as "every employer"."""
    if value is None or str(value).strip() == "":
        return None
    from .seed.sectors import SECTOR_ALIASES, resolve_sector
    out = resolve_sector(value)
    if out is None:
        raise OpenHireError(
            "ERR_UNKNOWN_SECTOR",
            f"Unknown sector {value!r}. Use autonomous_driving (自动驾驶 / 智驾), embodied_ai "
            "(具身 / 机器人), ai_infra (大模型 / AI), semiconductors (芯片 / 半导体), battery (动力电池), "
            "aerospace (商业航天 / 低空), finance (金融 / 银行; Hong Kong postings so far) or other.",
        )
    return out


def check_seniority(values: list[str] | str | None) -> list[str] | None:
    """Validate a seniority filter: a list of levels or aliases, refused when unknown.

    Like role_family, an unknown value is an error, not a silent no-op: "senoir" returning
    the whole index would read as "every posting matched"."""
    if values is None or values == []:
        return None
    if isinstance(values, str):
        values = [values]
    out: list[str] = []
    for v in values:
        key = str(v or "").strip().lower()
        if key in SENIORITY_LEVELS or key in SENIORITY_ALIASES:
            out.append(key)
        else:
            raise OpenHireError(
                "ERR_UNKNOWN_SENIORITY",
                f"Unknown seniority {v!r}. Use one or more of {', '.join(SENIORITY_LEVELS)}, "
                "or the aliases ic (intern, junior, senior, staff, unknown) and management "
                "(lead, manager, director).",
            )
    return out or None


def _touch_is_reported(job: Job, company: Company | None) -> bool:
    if not (job.updated_at and job.posted_at):
        return False
    if company is not None and company.ats_vendor in TOUCH_REPORTING_VENDORS:
        return True
    return _aware(job.updated_at) != _aware(job.posted_at)


# --- serialization ------------------------------------------------------------
def role_group(company_id: str, title: str) -> str:
    """Stable id shared by the same role posted in several cities.

    Employers routinely list one role once per location: MongoDB carries 22 live copies of
    "Enterprise Account Executive, Growth", Databricks 15 of one FDE role. Those rows are all
    genuinely distinct — different job_id, different apply_channel, different city — so we do
    NOT collapse them; a candidate with a visa or relocation constraint needs them apart.

    But nothing in the payload said they were siblings, so a client agent had to guess from
    string equality. It pays for that: ~20% of a `limit` budget goes to rows it already has
    (measured, stable across limit 5/10/20/50), and there is no way to ask for "more, but
    different". This field is the missing signal — group by it in one pass, then spend the
    rest of the budget on distinct roles.

    Grouping is exact on (company, case-folded title). Deliberately no clever stripping of
    trailing city names: that would merge only 1.4% more rows while risking merges of roles
    that are actually different. Predictable beats clever when the consumer is a machine.
    """
    norm = re.sub(r"\s+", " ", (title or "").strip().casefold())
    key = f"{company_id} :: {norm}"
    return "rg_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]


def date_signal_for(job: Job, company: Company | None) -> str | None:
    """The per-row caveat on datePosted, or None when the date is the employer's system's.

    `self_reported`: the employer typed this date into a roster (ats/self_reported.py); an
    ATS date is system-written and cannot be edited, this one can, and the row says so.
    `not_reported_by_ats`: the source carries no date at all, so datePosted is the day this
    index first saw the row.
    """
    if company is not None and getattr(company, "ats_vendor", None) == "self_reported":
        return "self_reported" if job.posted_at is not None else "not_reported_by_ats"
    return "not_reported_by_ats" if job.posted_at is None else None


def _extra_apply_hosts(company: Company | None) -> set[str]:
    """For a self-reported roster, the employer's own verified domain is the one host an
    apply link may be on (ats/self_reported.py); every other vendor has fixed ATS hosts."""
    if company is not None and getattr(company, "ats_vendor", None) == "self_reported":
        from .ats.self_reported import trusted_hosts

        return trusted_hosts(company.id)
    return set()


# --- plain language for the person reading the answer (0.8.30, reports/100) --------------
# A tester read "datePosted" on a Li Auto row as the employer's date (its system reports
# none), took ghost_score for a trust score, and asked for the dates "translated into words
# a normal user understands". These sentences are what the assistant should show; the
# fields stay beside them for anyone who wants the raw values.
LONG_OPEN_DAYS = 90


def _date_source(job: Job, company: Company | None) -> str:
    """employer_ats | employer_self_reported | index_first_seen: plainer than date_signal."""
    ds = date_signal_for(job, company)
    if ds == "self_reported":
        return "employer_self_reported"
    if ds == "not_reported_by_ats":
        return "index_first_seen"
    return "employer_ats"


def live_as_of(verified_at: dt.datetime | None, now: dt.datetime) -> dict | None:
    """How a posting's live status is said out loud: as of the day the employer's system last
    returned it. The index is read weekly, so "live" next to today's date reads as "checked
    today" when it was not (raised by the ASu-skills maintainer, 2026-12-25)."""
    if verified_at is None:
        return None
    day = _aware(verified_at).date()
    d = day.isoformat()
    if day >= now.date():
        return {"zh": f"雇主系统今天（{d}）仍返回这条岗位。",
                "en": f"The employer's system returned this posting today ({d})."}
    return {"zh": f"雇主系统在 {d} 仍返回这条岗位；今天的状态没有核实，要确认就让助手现读一次这家公司。",
            "en": (f"The employer's system still returned this posting on {d}; today's status is not verified. "
                   "To confirm it, have the assistant read this employer again now.")}


def dates_in_words(posted_day: dt.date | None, days_open: int | None, source: str,
                   verified_day: dt.date | None, correction: dict | None = None,
                   updated_day: dt.date | None = None, delisted_day: dt.date | None = None) -> dict:
    """One sentence per language about the dates on a posting, safe to show verbatim.
    Never says a posting is fake, dead or not hiring: it reports what was measured."""
    if posted_day is None or days_open is None:
        return {"zh": "这条岗位没有可用的日期。", "en": "This posting carries no usable date."}
    p = posted_day.isoformat()
    v_zh = f"；最近核验 {verified_day.isoformat()}，雇主系统当天仍返回这条岗位" if verified_day else ""
    v_en = f"; last verified {verified_day.isoformat()}, when the employer's system still returned it" if verified_day else ""
    if delisted_day is not None:
        # A closed row said "still returned it" next to status closed (get_job, persona night
        # 2026-11-22): the last sighting is history, the removal is the news.
        # What is known is two readings: the last one that returned the posting and the
        # first one that did not. The day the employer took it down lies between them and
        # is not known (ASu-skills PR 194 review, 2026-12-30).
        d = delisted_day.isoformat()
        seen_zh = f"最后一次读到是 {verified_day.isoformat()}，" if verified_day else ""
        seen_en = f"last returned on {verified_day.isoformat()}; " if verified_day else ""
        v_zh = f"；{seen_zh}本索引 {d} 发现雇主系统不再返回这条岗位（已下架，具体哪天撤下的不知道）"
        v_en = (f"; {seen_en}this index found on {d} that the employer's system no longer returned it "
                "(closed; the day it was taken down is not known)")
    # A count of days since the posting date, never "open N days": nobody watched the posting
    # on the days between readings, so the count cannot say it was up the whole time.
    if delisted_day is not None:
        n_zh = f"从这个日期到发现它不再返回相隔 {days_open} 天"
        n_en = f"{days_open} days from that date to the reading that found it gone"
    else:
        n_zh = f"距今 {days_open} 天"
        n_en = f"{days_open} days ago"
    if source == "index_first_seen":
        zh = f"雇主系统没有提供发布日期；本工具首次发现日期 {p}，{n_zh}，实际发布更早{v_zh}。"
        en = (f"The employer's system reports no posting date; this index first saw the posting on {p}, "
              f"{n_en}, and it was posted earlier than that{v_en}.")
    elif source == "employer_self_reported":
        zh = f"雇主自报发布日期 {p}（雇主自己填写的，不是系统记录），{n_zh}{v_zh}。"
        en = f"Posting date {p} as reported by the employer itself (typed in, not system-recorded), {n_en}{v_en}."
    elif source == "board_live":
        zh = f"招聘页自己标的发布日期 {p}，距今 {days_open} 天；本次是现读，不是索引记录。"
        en = f"Posting date {p} as the employer's board shows it, {days_open} days ago; read live just now, not from the index."
    else:
        zh = f"雇主发布日期 {p}，{n_zh}{v_zh}。"
        en = f"Employer posting date {p}, {n_en}{v_en}."
    if correction and correction.get("date_semantics") == "requisition_created":
        zh += "雇主说明这个日期是内部立项日，不是上线日，所以天数会偏大。"
        en += " The employer says this date is when the requisition was opened internally, not when it went live, so the day count overstates."
    if updated_day is not None and updated_day != posted_day:
        # The sentence refresh_index already carries, now on the row itself: an assistant read
        # days_since_update as "someone edited this recently" (persona test, 2026-11-03).
        u = updated_day.isoformat()
        zh += f"雇主系统最后保存于 {u}，保存不等于内容有改动。"
        en += f" The employer's system last saved it on {u}; saved does not mean edited."
    if days_open > LONG_OPEN_DAYS and delisted_day is None:
        zh += "发布已久，投递前建议先确认仍在招。"
        en += " Posted a while ago; worth confirming it is still being filled before you apply."
    return {"zh": zh, "en": en}


_CJK = re.compile(r"[\u4e00-\u9fff]")


def _visa_item(requirements: dict | None, description: str | None) -> dict | None:
    """Visa sponsorship as the posting states it (reports/124). Not stated is only said for
    a posting written in English: a Chinese posting for a role in China does not discuss
    visas, and flagging every one of them would be noise."""
    req = requirements or {}
    visa, quote = req.get("visa_sponsorship"), req.get("visa_quote")
    if visa == "not_offered":
        return {"code": "visa_sponsorship_not_offered",
                "zh": f"启事写明不办工作签证或要求本国身份（原话：{quote}）。需要签证的话，这个岗位大概率走不通。",
                "en": f"The posting says it does not sponsor a work visa or requires citizenship (its words: \"{quote}\")."}
    if visa == "offered":
        return {"code": "visa_sponsorship_offered",
                "zh": f"启事写明可以办签证（原话：{quote}）。具体能不能转 H-1B、能不能用你现在的身份，仍要问招聘方。",
                "en": f"The posting says it sponsors visas (its words: \"{quote}\"). Whether that covers an H-1B transfer or your current status is still a question for the recruiter."}
    desc = description or ""
    if len(desc) >= 300 and len(_CJK.findall(desc)) < len(desc) * 0.05:
        return {"code": "visa_sponsorship_not_stated",
                "zh": "启事没写是否办工作签证。需要签证的话，投递前先问招聘方。",
                "en": "The posting does not say whether it sponsors a work visa; ask the recruiter before applying if you need one."}
    return None


_TEXT_INVITES_GRADS = re.compile(r"(接受|欢迎|可接受)[^。；;\n]{0,8}(应届|校招|毕业生)|new grad(uate)?s? (are )?welcome", re.I)


def check_before_apply(*, date_source: str, days_open: int | None, salary_stated: bool,
                       remote_scope: str | None, apply_ok: bool, correction: dict | None,
                       visa: dict | None = None, salary_note: str | None = None,
                       requirements: dict | None = None, apply_url: str | None = None,
                       title: str | None = None, seniority: str | None = None,
                       description: str | None = None) -> list[dict]:
    """What a reader should confirm before applying, each item from a measured fact.
    An empty list means nothing on this row stood out, not that the posting is vetted."""
    out: list[dict] = []
    if date_source == "index_first_seen":
        out.append({"code": "no_employer_date",
                    "zh": "雇主系统没有提供发布日期，天数是从本工具首次发现算起的，实际发布更早。",
                    "en": "The employer's system reports no posting date; the day count runs from when this index first saw it, and the posting is older than that."})
    elif date_source == "employer_self_reported":
        out.append({"code": "self_reported_date",
                    "zh": "发布日期是雇主自己填写的，不是系统记录。",
                    "en": "The posting date was typed in by the employer, not recorded by a system."})
    if days_open is not None and days_open > LONG_OPEN_DAYS:
        out.append({"code": "open_over_90d",
                    "zh": f"发布日期距今 {days_open} 天，投递前先确认仍在招。",
                    "en": f"Posted {days_open} days ago; confirm it is still being filled before applying."})
    if not salary_stated:
        if salary_note == "ats_range_below_plausible_floor":
            # The employer DID publish figures; we declined to show them as annual or monthly
            # pay. Saying "no salary stated" here contradicted salary_note on the same row and
            # the assistant repeated the wrong half (persona test, 2026-11-03: a Figure intern
            # role with an hourly rate in an "annual" field).
            out.append({"code": "salary_unclear",
                        "zh": "雇主写了薪资，但数值看起来不像年薪或月薪（可能是时薪、日薪或单位写错），原始数字在 salary_raw，请到原页面确认。",
                        "en": "The employer published a pay range, but the figures do not look like annual or monthly pay (possibly hourly, daily or a unit error); the raw numbers are in salary_raw, confirm on the original page."})
        else:
            out.append({"code": "salary_not_stated",
                        "zh": "雇主没有写薪资。",
                        "en": "The employer states no salary."})
    if remote_scope == "unknown":
        out.append({"code": "remote_scope_unknown",
                    "zh": "标了远程，但哪些地区能申请没有写清。",
                    "en": "Marked remote, but which regions qualify is not stated."})
    if not apply_ok:
        out.append({"code": "apply_link_unrecognised",
                    "zh": "投递链接在本工具不认识的域名上，先从公司官网核对再打开。",
                    "en": "The apply link is on a host this tool does not recognise; check it against the company's own site first."})
    if correction and correction.get("status") == "closed":
        out.append({"code": "employer_says_closed",
                    "zh": "雇主自己说明这个岗位已经关闭，虽然系统仍在返回它。",
                    "en": "The employer itself says this role is closed, although its system still returns it."})
    if correction and correction.get("date_semantics") == "requisition_created":
        out.append({"code": "date_is_requisition_created",
                    "zh": "雇主说明日期是内部立项日，不是上线日。",
                    "en": "The employer says the date is the internal requisition date, not the go-live date."})
    if (seniority == "unknown" and title and re.search(r"经理|(?<![a-z])managers?(?![a-z])", title, re.I)
            and not _FUNCTION_MANAGER_TITLE.search(title) and not _FUNCTION_MANAGER_ZH.search(title)):
        # 招聘经理 / Project Manager: the word names a grade in some firms and a team in others
        # (persona test, 2026-11-04: it slipped into an individual-contributor list unflagged).
        out.append({"code": "manager_title_unclear",
                    "zh": "标题带「经理」，但启事没写是否带团队，投递前问清是个人岗还是管理岗。",
                    "en": "The title says manager, but the posting does not say whether the role leads a team; ask before applying."})
    if ((requirements or {}).get("hire_track") == "campus" and apply_url and "/social/" in apply_url
            and not _TEXT_INVITES_GRADS.search(description or "")):
        # Unless the posting's own text invites graduates: 普渡 "接受优秀校招生" under /social/ still
        # drew "confirm it takes new graduates" (persona night 2026-11-19).
        # Beisen's zhiye portals file campus and experienced hires under /campus/ and /social/;
        # a title saying 校招 under /social/ is worth a question (persona test, 2026-11-03).
        out.append({"code": "campus_posting_in_social_channel",
                    "zh": "雇主系统把这条放在社招栏目下（链接含 /social/），请确认是否收应届生。",
                    "en": "The employer's system files this under experienced hires (the link contains /social/); confirm it takes new graduates."})
    if visa:
        out.append(visa)
    return out


def _sector_of(company_id: str | None) -> str | None:
    from .seed.sectors import sector_of
    return sector_of(company_id)


def text_not_kept(job: Job) -> dict | None:
    """Said of a posting whose text the public snapshot left out (0.9.10): the snapshot keeps
    a closed posting's description for 30 days after the employer took it down, and the row
    after that. None for every other posting, a live one always.

    Without it the row would read as a posting that stated nothing: the degree, the years and
    the visa line are read from the text when the row is built, and an absent text gives the
    same nulls as a silent one. The marker is the row's own (`content_hash`), written by the
    snapshot build, so a posting whose employer gave no description is not mistaken for this."""
    if job.content_hash != TEXT_NOT_KEPT:
        return None
    from . import config
    from .pipeline.snapshot import TEXT_KEPT_DAYS
    closed = _aware(job.delisted_at).date().isoformat() if job.delisted_at is not None else None
    return {
        "kept_days": TEXT_KEPT_DAYS,
        "closed_on": closed,
        "archive_url": config.ARCHIVE_URL,
        "zh": (f"这条岗位已下架（本索引 {closed} 发现雇主系统不再返回它）。公开索引只把已下架岗位的全文留 {TEXT_KEPT_DAYS} 天，所以这里没有它的正文；"
               "标题、日期、薪资和当时从正文读出的技能标签都还在。学历、年限、签证这几项要从正文读，"
               f"现在是空的，原因是正文不在，不是启事没写。当时的全文在归档文件里：{config.ARCHIVE_URL}"),
        "en": (f"This posting is closed (this index found on {closed} that the employer's system no longer returned it). The public index keeps the full text of a closed "
               f"posting for {TEXT_KEPT_DAYS} days, so its text is not in this index; the title, the dates, the pay "
               "and the skills read from the text at the time are. Degree, years and visa are read from the "
               "text, and they are empty here because the text is absent, not because the posting was "
               f"silent. The text as it was is in the archive file: {config.ARCHIVE_URL}"),
    }


# One line in place of the usual list: nothing about a posting's text can be confirmed from
# an index that does not hold the text.
_NOT_KEPT_CHECK = {
    "code": "posting_text_not_kept",
    "zh": "这条已下架，公开索引里没有它的正文，要求核对不了；当时的全文在归档文件里。",
    "en": "Closed, and its text is not in the public index, so what it asked for cannot be checked here; the text as it was is in the archive file.",
}


def job_posting(job: Job, company: Company | None, requested_skills: list[str], now: dt.datetime) -> dict:
    """schema.org/JobPosting + the five OpenHire fields (protocol contract)."""
    mq = match_quality(requested_skills, job.skills, job.title)
    fr = freshness(_freshness_anchor(job), now)
    # datePosted is the employer's REAL posting date (ATS), not our crawl date; fall back
    # to first_seen_at only when the ATS exposed no date. days_open = age of the posting,
    # in calendar days, and the SAME number feeds ghost_reason below: the two used to be
    # computed separately (calendar days here, floored elapsed seconds there) and differed
    # by one on every row, "days_open 848" beside "open 847d".
    posted = _aware(job.posted_at or job.first_seen_at)
    age_days = (now.date() - posted.date()).days if posted else None
    if posted and job.delisted_at is not None:
        # A closed posting stopped being open the day the employer's system stopped returning
        # it. Counted to today, one posted in May and taken down in July read "open 202 days"
        # in December, beside "closed" (0.9.10). Only get_job and check_posting show closed
        # rows; a search never does.
        age_days = max(0, (_aware(job.delisted_at).date() - posted.date()).days)
    _remote = effective_remote(job.remote_policy, job.location, job.description_raw)
    _rs, _regions = classify_remote(_remote, job.location, job.description_raw)
    _sal_lo, _sal_hi, _sal_note = usable_salary(
        job.salary_min, job.salary_max, getattr(job, "salary_period", None)
    )
    _apply_ok = apply_url_is_trusted(job.apply_channel, extra_hosts=_extra_apply_hosts(company))
    _req = requirements_from_text(job.title, job.description_raw)
    _sen = seniority_basis(job.title, job.description_raw)
    _touched = _touch_is_reported(job, company)
    _not_kept = text_not_kept(job)
    return {
        "@type": "JobPosting",
        "job_id": job.id,
        "title": job.title,
        "company": company.name if company else job.company_id,
        "company_id": job.company_id,
        # Same role, several cities → same role_group. See role_group() above.
        "role_group": role_group(job.company_id, job.title),
        # The employer's sector (seed/sectors.py): autonomous_driving | embodied_ai | ai_infra |
        # semiconductors | battery | aerospace | finance | other, or null for a board the user added themselves.
        "sector": _sector_of(job.company_id),
        "datePosted": posted.date().isoformat() if posted else None,
        "days_open": age_days,
        # Present only when the employer's ATS or mirror reports NO posting date at all
        # (Li Auto's first-party API carries none). datePosted and days_open above are
        # then anchored on the day WE first saw the row, and a reader must not take them
        # for the employer's own date. Same shape as update_signal below, and same rule:
        # this names a limit of the source, not a fact about the employer.
        **({"date_signal": _ds} if (_ds := date_signal_for(job, company)) else {}),
        "location": job.location,
        "remote_policy": _remote,
        "remote_scope": _rs,          # worldwide | region_locked | country_locked | null
        "eligible_regions": _regions,  # matched regions/countries ([] = worldwide/unknown)
        "role_family": effective_role_family(getattr(job, "role_family", None), job.title),
        "skills": list(job.skills or []),
        "salary_min": _sal_lo,
        "salary_max": _sal_hi,
        "salary_currency": job.salary_currency if (_sal_lo or _sal_hi) else None,
        # Present only when we dropped something, and it names WHICH shape we hit, so a
        # caller can tell "the employer did not say" from "their ATS said something
        # impossible".
        **({"salary_note": _sal_note} if _sal_note else {}),
        # The employer's own figures when we declined to publish them as pay: the reader can
        # still see "22 to 27 USD, period annual" and judge it an hourly rate.
        **({"salary_raw": {"min": job.salary_min, "max": job.salary_max, "currency": job.salary_currency,
                           "period": getattr(job, "salary_period", None) or "annual"}}
           if _sal_note == "ats_range_below_plausible_floor" else {}),
        # The period the employer published the figure in — without it a monthly CNY
        # number is indistinguishable from an annual one.
        "salary_period": getattr(job, "salary_period", None) or "annual",
        "salary_inferred": job.salary_inferred,
        # ---- the five OpenHire protocol fields ----
        "verified_at": _aware(job.verified_at).isoformat() if job.verified_at else None,  # ①
        "source": job.source,                                                             # ②
        "ghost_score": round(job.ghost_score, 4) if job.ghost_score is not None else None,  # ③
        # Not a protocol field — a plain-language gloss on ③, because ① and ③ can both be
        # true at once ("confirmed live today" + "open for a year") and the pair reads as a
        # contradiction without it.
        # The employer's own last-touched timestamp. Only some ATSes report one: Greenhouse
        # and Moka do (a field of their own, distinct from the posting date), while Ashby
        # and Lever have no such field (the adapters store nothing, and older snapshots
        # carry the posting date copied into this column) and Beisen's ChangeDate equals
        # the posting date on 97% of rows. Where the vendor reports it, an equal timestamp
        # means "published and not edited since" and is shown as such: a row Greenhouse
        # published yesterday used to come back `update_signal: not_reported_by_ats` because
        # nothing had touched it yet, which said the opposite of the truth. Where the
        # vendor does not, or only echoes, we must NOT present it as "last touched", because
        # "untouched for 368 days" would then describe the vendor's API rather than the
        # employer, and it reads as an accusation. Null here means "this ATS does not
        # report it", never "abandoned". Honest limit even when real: an ATS bumps it on
        # any edit or re-publish, so it means "touched", not necessarily "content changed".
        **(
            {
                "updated_at": _aware(job.updated_at).isoformat(),
                "days_since_update": int(
                    (now - _aware(job.updated_at)).total_seconds() // 86400
                ),
            }
            if _touched
            else {"updated_at": None, "days_since_update": None,
                  "update_signal": "not_reported_by_ats"}
        ),
        # What the employer said about THIS role, if they claimed and said anything. It sits
        # beside ghost_score and never on it: the score is a locked pure function, and a
        # claim that could move it would be a ranking parameter you can buy by other means.
        # Absent for the overwhelming majority of rows, which is the honest default.
        **(
            {"employer_correction": _corr}
            if (_corr := employer_correction(job.company_id, job.title))
            else {}
        ),
        "ghost_reason": (
            # Mirror the anchor the pipeline actually scored against: the employer's own
            # posting date when the ATS gives one, else the day we first saw it. Using
            # first_seen_at unconditionally would narrate "open 48d" next to a stored 1.0,
            # which is a worse answer than staying silent. Same calendar-day count as
            # days_open, so the two numbers on one row never disagree.
            (ghost_reason(job.relist_count or 0, float(age_days))
             # Counted from the day this index first saw the row when the employer's system
             # gives no date, so the figure is a floor, not the age (persona test, 2026-10-29).
             + (" (at least: counted from the day OpenHire first saw it; the employer's system gives no date)"
                if date_signal_for(job, company) == "not_reported_by_ats" else ""))
            if age_days is not None else None
        ),
        # ④ The employer's own commitment. Falls back to what they declared for the whole
        # company when they claimed it, so a claim covers roles posted afterwards too.
        # Null means "no employer has claimed this tenant" — never "we could not work it
        # out", because working it out is not something we are able or willing to do.
        "response_sla_days": (
            job.response_sla_days
            if job.response_sla_days is not None
            else (company.response_sla_days if company is not None else None)
        ),
        # ⑤ — but only if it still points at an ATS host we recognise. This string came
        # from a third party's API and an agent may open it, so an unrecognised host is
        # reported rather than handed over. See ats.base.apply_url_is_trusted.
        "apply_channel": job.apply_channel if _apply_ok else None,
        **({} if _apply_ok else {
            "apply_channel_blocked": job.apply_channel,
            "apply_channel_note": (
                "This employer's ATS returned an apply URL on a host we do not recognise, "
                "so it is reported instead of offered. Open it only after checking it "
                "yourself, and prefer the company's own careers page."
            ),
        }),
        # ---- plain language (0.8.30): the level the title names, where the date comes
        # from, the dates as a sentence, and what to confirm before applying. _ds and _corr
        # were bound by the walrus expressions above; a dict display evaluates in order.
        # The title's level, or "manager" when the title names none and the text plainly gives
        # the role a team to run (pipeline.extract.seniority_for).
        "seniority": _sen["level"],
        # What the level rests on: "title", "description" (with the posting's own words in
        # seniority_quote) or "none". Quote it; never supply a reason of your own.
        "seniority_basis": _sen["basis"],
        **({"seniority_quote": _sen["quote"]} if _sen["quote"] else {}),
        # What the posting itself asks for: lowest required degree, fewest years, campus /
        # intern track (pipeline.extract.requirements_from_text). Read from the text with free
        # rules at read time; null means the posting did not say, not "none required".
        "requirements": _req,
        # Only on a closed posting whose text the public snapshot no longer carries: the
        # nulls in `requirements` then mean "the text is not here", and this says so.
        **({"text_not_kept": _not_kept} if _not_kept else {}),
        "date_source": _date_source(job, company),
        "dates_in_words": dates_in_words(
            posted.date() if posted else None, age_days, _date_source(job, company),
            _aware(job.verified_at).date() if job.verified_at else None, _corr,
            updated_day=_aware(job.updated_at).date() if _touched else None,
            delisted_day=_aware(job.delisted_at).date() if job.delisted_at else None,
        ),
        # On a closed posting the days it was open are history: "confirm it is still being
        # filled" under "closed" is advice about a posting nobody can apply to.
        "check_before_apply": [dict(_NOT_KEPT_CHECK)] if _not_kept else check_before_apply(
            date_source=_date_source(job, company),
            days_open=None if job.delisted_at is not None else age_days,
            salary_stated=bool(_sal_lo or _sal_hi), remote_scope=_rs, apply_ok=_apply_ok,
            correction=_corr,
            visa=_visa_item(_req, job.description_raw),
            salary_note=_sal_note, requirements=_req, apply_url=job.apply_channel,
            title=job.title, seniority=_sen["level"], description=job.description_raw,
        ),
        # ---- ranking transparency (client may re-rank; server sort is fixed) ----
        # WHICH requested skills this row actually carries. A reviewer searched `rust`,
        # got ten rows all titled "Security Engineer", and filed a filter bug; the filter
        # was right and the titles simply did not show the reason. A match_quality of 1.0
        # with no way to see what matched asks the reader to trust a number over their own
        # eyes, and when the two disagree they are right to trust their eyes.
        # Folded on both sides, then reported in the ROW's own spelling: the caller asked
        # for "computer vision", the posting says "computer-vision", and the useful answer
        # is the tag the posting actually carries.
        "matched_skills": sorted(
            tag for tag in (job.skills or [])
            if normalize_skill(tag) in set().union(
                set(), *(expand_skill(x) for x in (requested_skills or []))
            )
        ),
        "match_quality": round(mq, 4),
        "freshness": round(fr, 4),
        "rank_score": round(rank_score(mq, fr), 6),
    }


# --- hard filter + fixed ranking ---------------------------------------------
def _freshness_anchor(job: Job) -> dt.datetime:
    """The employer's clock for ranking: the POSTING date. posted_at when the ATS reports
    one, else the day this index first saw the row, else verified_at (the index build
    time, identical on every row, so it orders nothing and is only the last resort).

    Not updated_at. Ranking on "last touched" put a 470-day-old Motional posting that an
    editor had touched yesterday above a 3-day-old Torc one, and gave 17 Waymo rows aged
    6 to 289 days one identical score because one weekly edit had touched them all. A
    touch is not a posting: the row still reports it as updated_at / days_since_update,
    beside the ranking, never inside it.
    """
    return job.posted_at or job.first_seen_at or job.verified_at


def resolve_company(session: Session, query: str) -> list[Company]:
    """Turn what a caller actually types into company rows.

    Agents ask "what is Unitree hiring?", never "company_id='unitree'". Names in this index
    are bilingual ("宇树科技 Unitree", "小鹏汽车 XPeng"), so a caseless substring over the
    name catches either half, and an exact id match keeps the machine-readable path working.
    Exact hits win outright — otherwise searching "Robotics" would drown a company actually
    named Robotics in every other firm with the word in its name.
    """
    q = (query or "").strip()
    if not q:
        return []
    low = q.casefold()
    rows = list(session.execute(select(Company)).scalars())
    exact = [c for c in rows if c.id.casefold() == low or (c.name or "").casefold() == low]
    if exact:
        return exact
    return [c for c in rows
            if low in c.id.casefold() or low in (c.name or "").casefold()]


# Rows read per round trip to the database while scanning the live set. The scan used to load
# every live posting, description included, into one list: with 52,405 rows in a 355 MB index
# (2026-11-30) the first search after a start took the server from 86 MB to a 466 MB peak, on
# a hosted instance that has 512 MB. Its process died in the middle of the deploy check for
# 0.9.2 (run 47847697992: a tool call answered 200 with an empty body, then 503).
SCAN_BATCH = 400


def _storage_order(session: Session):
    """A row's place in the order the table holds the postings in (SQLite's rowid: the order
    they were first written). A scan used to come back in that order, and a stable sort let
    equal scores fall in it. The scan now reads an index, which is ordered otherwise, so
    whoever ranks its rows breaks ties on this and the order of a result is what it was."""
    return literal_column("jobs.rowid") if session.get_bind().dialect.name == "sqlite" else Job.id


def _scan_filter_on(session: Session, column):
    """`column` for a filter of the live scan, written so that SQLite does not answer the scan
    from another index on that column (the unary plus of sqlite.org/optoverview.html). One
    employer's postings are a short range of ix_jobs_company, but that index holds a part of
    what a scan reads: every row found through it would then be fetched from the table, text
    and all, and a sector names fifty employers at once."""
    if session.get_bind().dialect.name == "sqlite":
        return literal_column(f"+jobs.{column.key}", type_=column.type)
    return column


# A scan asks the same two questions of the same strings thousands of times: 28,592 live
# postings carry 10,854 different tags between them, and far fewer titles than rows. Both
# answers depend on the string alone, so each is worked out once per process.
@functools.lru_cache(maxsize=65536)
def _folded_tag(tag: str | None) -> str:
    return normalize_skill(tag)


@functools.lru_cache(maxsize=65536)
def _level_in_title(title: str | None) -> str:
    return seniority_from_title(title)


@functools.lru_cache(maxsize=65536)
def _family_in_scan(stored: str | None, title: str | None, hr_search: bool) -> str:
    """The family a role_family filter holds a row to: the stored one as read today, else
    what the free title rule is sure of, else "" (not known: the row stays in). An HR search
    takes an unclassified row only when its title names an HR job."""
    family = effective_role_family(stored, title) or ""
    if not family:
        family = classify_role_family_heuristic(title or "") or ("unclassified" if hr_search else "")
    return family


# --- a scan decodes what it keeps (0.9.9) -----------------------------------------------
# 0.9.8 made a scan read an index instead of the table, and what was left of a search's time
# was arithmetic: every live row had its tag list parsed and its three dates built before the
# filter looked at it, and a search for "python" keeps 6,743 rows of 28,404. On the hosted
# endpoint's tenth of a processor core that was four to five seconds a search (reports/169).
# A scan now reads those columns the way SQLite stores them, as text, and decodes a tag
# list once per different list and a date only when somebody asks for it.

def _as_stored(session: Session, column):
    """`column` as SQLite keeps it (text), under its own name. Elsewhere the column."""
    if session.get_bind().dialect.name == "sqlite":
        return type_coerce(column, Text).label(column.key)
    return column


def _stored_time(session: Session) -> Callable[[Any], Any]:
    """What turns a date read through `_as_stored` into the value the column's own type
    gives: the type's own converter, so the two cannot differ."""
    dialect = session.get_bind().dialect
    return Job.posted_at.type.dialect_impl(dialect).result_processor(dialect, None) or (lambda v: v)


def _tag_sets(tags) -> tuple[tuple, frozenset, frozenset]:
    """(the tags, their folded forms, the folded forms of the ones that are not blank)."""
    tags = tuple(tags or ())
    folded = frozenset(_folded_tag(x) for x in tags)
    named = frozenset(_folded_tag(x) for x in tags if x)
    return tags, folded, (folded if named == folded else named)


_NO_TAGS = _tag_sets(())


@functools.lru_cache(maxsize=32768)
def _tags_stored(stored: str) -> tuple[tuple, frozenset, frozenset]:
    # 9,084 different lists on 28,592 live postings (2026-12-08): two rows in three reuse one.
    return _tag_sets(json.loads(stored))


def _tags(value) -> tuple[tuple, frozenset, frozenset]:
    """`_tag_sets` of a row's skills column, however the scan read it."""
    if value is None:
        return _NO_TAGS
    return _tags_stored(value) if value.__class__ is str else _tag_sets(value)


@functools.lru_cache(maxsize=32768)
def _match_stored(requested: tuple, stored: str, title: str | None) -> float:
    # Asked again for the same rows by the next page of a search and by every check of a watch.
    return match_quality(list(requested), list(_tags_stored(stored)[0]), title)


def _match(requested: tuple, value, title: str | None) -> float:
    """pipeline.ranking.match_quality of a row whose skills column the scan read as `value`."""
    if value.__class__ is str:
        return _match_stored(requested, value, title)
    return match_quality(list(requested), list(value or ()), title)


class ScanRow:
    """One live posting as a scan hands it back: where it sits in the table (`seq`, see
    `_storage_order`), id, company_id, title, location, remote_policy, role_family and the
    three dates. Not a posting: whoever needs more loads it by id. A date is built when it
    is first asked for (ranking asks for the posting date alone)."""

    __slots__ = ("seq", "id", "company_id", "title", "location", "remote_policy", "role_family",
                 "_posted", "_first_seen", "_verified", "_time")
    _fields = ("seq", "id", "company_id", "title", "location", "remote_policy", "role_family",
               "posted_at", "first_seen_at", "verified_at")

    def __init__(self, columns, time: Callable[[Any], Any]):
        (self.seq, self.id, self.company_id, self.title, self.location, self.remote_policy,
         self.role_family, self._posted, self._first_seen, self._verified) = columns
        self._time = time

    @property
    def posted_at(self) -> dt.datetime | None:
        v = self._posted
        if v.__class__ is str:
            v = self._posted = self._time(v)
        return v

    @property
    def first_seen_at(self) -> dt.datetime | None:
        v = self._first_seen
        if v.__class__ is str:
            v = self._first_seen = self._time(v)
        return v

    @property
    def verified_at(self) -> dt.datetime | None:
        v = self._verified
        if v.__class__ is str:
            v = self._verified = self._time(v)
        return v


def _stale_text_column():
    """The description of a row whose stored text rules are not today's, NULL for every other
    row: a scan that needs only the rules reads the text of the rows it still has to read."""
    return case((Job.text_rules_v == text_rules.RULES_VERSION, null()), else_=Job.description_raw)


def _rules_from(session: Session, job_id: str, title: str | None, version: str | None,
                stored: str | None, text: str | None):
    """What the scan filters on in a posting's text (pipeline.text_rules), to be indexed by
    level / min_years / hire_track / entry: the stored answer when today's rules wrote it,
    else the rules read from `text`, each only when asked for."""
    have = text_rules.answers(version, stored)
    if have is not None:
        return have
    if version == text_rules.RULES_VERSION and text is None:
        # The version said "fresh", so the text was left on disk, and the answer turned out
        # unreadable. Fetch this one row's text instead of answering from nothing.
        text = session.execute(select(Job.description_raw).where(Job.id == job_id)).scalar()
    return text_rules.FromText(title, text)


def _scan_matches(session: Session, *args, **filters) -> Iterator[tuple[Any, float]]:
    """(scan row, score) for each live posting that passes the hard filter. See `_scan`."""
    for row, score, _ in _scan(session, *args, **filters):
        yield row, score


def _scan(
    session: Session,
    skills: list[str] | None,
    remote: bool | None,
    min_salary: int | None,
    since: dt.datetime | None,
    now: dt.datetime,
    required_skills: list[str] | None = None,
    currency: str | None = None,
    require_stated_salary: bool = False,
    remote_scope: str | None = None,
    role_family: str | None = None,
    company_ids: list[str] | None = None,
    location: str | None = None,
    title: str | list[str] | None = None,
    seniority: list[str] | None = None,
    sector: str | None = None,
    entry_level: bool = False,
    posted_within_days: int | None = None,
    title_exclude: str | list[str] | None = None,
    want_rules: bool = False,
    count_unstated: dict | None = None,
    skills_seen: set | None = None,
) -> Iterator[tuple[ScanRow, float, Any]]:
    """Server-side HARD FILTER (skills ∩/∀, remote, salary, freshness window) and the score of
    each live posting that passes, in no promised order.

    What comes back is a ScanRow, not a posting: `seq` (its place in the table, see
    `_storage_order`: rank on it to break ties), id, company_id, title, location,
    remote_policy, role_family, posted_at, first_seen_at, verified_at. Those, the skill tags
    and the stored text rules are all the scan asks the database for, and all of them are in
    one index of the live postings (db/migrate.py, ix_jobs_live_scan): a scan reads that index
    and not the table, whose every row carries the description in front of the columns a
    search needs. Whoever needs more of a posting loads it by id, a page at a time.

    Two things a caller would otherwise scan a second time for, counted on the way:
    `count_unstated`, a dict, has its "entry_level_unstated" raised by one for each posting
    that passes every filter but entry_level and says nothing either way about new graduates
    (only when entry_level is asked for); `skills_seen`, a set, receives each requested skill
    that some live row carries under any of its spellings (`skill_diagnostics` then has no
    need to read the tag vocabulary for it).

    A stream: rows are read SCAN_BATCH at a time and a caller that keeps none of them holds
    one batch at most. The filters that decide on the text (seniority, entry_level) read the
    answers stored beside the row (pipeline.text_rules) and the text itself only for a row
    whose stored answer is not today's; remote_scope reads the text of the remote rows it is
    about. The third item is the row's text rules when `want_rules` asks for them, else
    whatever the filters happened to read (possibly None)."""
    terms = title_terms(title)
    # Title words to keep OUT ("not 专家", "no manager titles"): a user asked for exactly this
    # and the assistant had to filter by hand on every pull (persona test, 2026-11-03).
    ex_terms = title_terms(title_exclude)
    # The level the title names (pipeline.extract.seniority_for). A hard filter like
    # the others and never a ranking input: "Senior Manager, Perception Data" outranked every
    # engineer on a perception search because it was the newest, and nothing could keep it out.
    keep_levels = expand_seniority(seniority)
    # The junior end only (a new graduate's intern / junior / unknown): a title naming no level
    # whose text asks for EXPERIENCED_YEARS or more is not it.
    junior_only = keep_levels is not None and keep_levels <= {"intern", "junior", "unknown"}
    # Live = not delisted AND returned by the employer's system within 30 days (reports/101).
    reads_rules = keep_levels is not None or entry_level or want_rules
    whole_text = bool(remote_scope)
    # The tags are decoded for every row they are asked of, so they are asked of none when
    # the search names no skill (match_quality is then 1.0 whatever a row carries).
    requested = list(skills or []) or list(required_skills or [])
    reads_skills = bool(skills or required_skills)
    # The first ten are a ScanRow, in its order; the rest are found by position (a row is read
    # by position: by name costs more than the filter does).
    cols = [_storage_order(session).label("seq"), Job.id, Job.company_id, Job.title, Job.location,
            Job.remote_policy, Job.role_family, _as_stored(session, Job.posted_at),
            _as_stored(session, Job.first_seen_at), _as_stored(session, Job.verified_at)]
    i_tags = i_rules = i_text = None
    if reads_skills:
        i_tags = len(cols)
        cols.append(_as_stored(session, Job.skills))
    if reads_rules:
        i_rules = len(cols)
        cols += [Job.text_rules_v, Job.text_rules]
    if whole_text or reads_rules:
        i_text = len(cols)
        # Every remote row's text, or the text of a row whose stored rules still have to be read.
        cols.append((Job.description_raw if whole_text else _stale_text_column()).label("text"))
    stmt = select(*cols).where(live_clause(verified_cutoff(session)))
    if remote_scope:
        # Only a remote posting has a scope (classify_remote), so only those are read.
        stmt = stmt.where(Job.remote_policy == "remote")

    employer = _scan_filter_on(session, Job.company_id)
    if company_ids is not None:
        # An empty list means the caller named a company that does not exist. Filtering on
        # an empty IN would be a silent no-op, which is the one answer we must not give.
        stmt = stmt.where(employer.in_(company_ids))
    if sector:
        from .seed.sectors import company_ids_in
        stmt = stmt.where(employer.in_(company_ids_in(sector)))
    if remote is True:
        stmt = stmt.where(Job.remote_policy == "remote")
    if location:
        # A caseless substring over the ATS location text, in either language: "北京",
        # "Beijing", "Remote", "Mountain View". A seeker leaving China could not exclude
        # China-onsite rows and a seeker in Beijing could not keep only Beijing ones.
        # Alias-aware for the cities employers spell several ways (see _LOCATION_GROUPS):
        # 广州 also reaches "广东·天河区", Beijing also reaches "北京市".
        stmt = stmt.where(_location_clause(location))
    if min_salary is not None:
        # Keep jobs whose stated pay could meet the floor. Unstated pay is KEPT here (it
        # cannot be ruled out) unless require_stated_salary asks to exclude it.
        # min_salary is an ANNUAL floor, so monthly-quoted pay (Chinese portals) is
        # annualised for the comparison only — the stored figures are never rewritten.
        ann_max, ann_min = _annualised(Job.salary_max), _annualised(Job.salary_min)
        stmt = stmt.where(
            (Job.salary_max.isnot(None) & (ann_max >= min_salary))
            | (Job.salary_min.isnot(None) & (ann_min >= min_salary))
            | (Job.salary_min.is_(None) & Job.salary_max.is_(None))
        )
    if require_stated_salary:
        # "Stated" has to mean stated in a figure we will actually publish. A row we blank
        # out at read time is not stated pay, however many numbers its ATS returned.
        stmt = stmt.where(
            (Job.salary_min.isnot(None) | Job.salary_max.isnot(None)) & _salary_is_usable()
        )
    if currency:
        # A currency filter is meaningful only for stated pay → excludes unstated.
        stmt = stmt.where(Job.salary_currency == currency.upper(), _salary_is_usable())
    if since is not None:
        stmt = stmt.where(Job.first_seen_at > since)
    if posted_within_days:
        # By the employer's own posting date, or the day this index first saw a row whose
        # system reports none (the same date days_open counts from). A seeker on Zhihu:
        # "超过14天的岗位往往希望就不是那么大了" (reports/114).
        stmt = stmt.where(func.coalesce(Job.posted_at, Job.first_seen_at) >= now - dt.timedelta(days=int(posted_within_days)))

    # Separator-insensitive and alias-aware on the request side (see expand_skill): a
    # requested skill matches a row when ANY of its spellings is on the row.
    req_sets = [expand_skill(x) for x in (skills or []) if x]
    required_sets = [expand_skill(x) for x in (required_skills or []) if x]
    rf = (role_family or "").lower() or None

    patterns = _title_patterns(terms)
    excluded = _exclusions(ex_terms)
    asked = tuple(requested)
    to_time = _stored_time(session)
    # Requested skills no row has shown yet, each with its spellings.
    unseen = ({t: expand_skill(t) for t in {*(skills or []), *(required_skills or [])} if t}
              if skills_seen is not None and reads_skills else {})
    if count_unstated is not None and entry_level:
        count_unstated["entry_level_unstated"] = 0     # this scan's own count, whatever the dict held

    for r in session.execute(stmt.execution_options(yield_per=SCAN_BATCH)):
        title_ = r[3]
        rules = None   # the row's text rules, read at most once and only when a filter asks
        if reads_skills:
            _, job_skills, named = _tags(r[i_tags])
            if unseen:
                for tag in [t for t, aliases in unseen.items() if aliases & named]:
                    del unseen[tag]
                    skills_seen.add(tag)
            if req_sets and not any(aliases & job_skills for aliases in req_sets):
                continue  # ANY-overlap (skills 交集)
            if required_sets and not all(aliases & job_skills for aliases in required_sets):
                continue  # AND — every required skill must be present
        if remote_scope:
            scope, _ = classify_remote(r[5], r[4], r[i_text])
            if scope != remote_scope:
                continue
        # A row whose role_family is still null has not been classified yet; the newest
        # postings are exactly the ones the weekly classifier has not reached. Excluding
        # them hid a 19-day Torc BEV role from a watch on role_family="engineering". A
        # filter excludes rows known to be OTHER families, never rows we have not read.
        # "Known" includes what the free title rule is sure of: with 43% of live rows still
        # unclassified (2026-10-19), role_family="hr" otherwise returned mostly engineers.
        # HR is decided by the title alone, so an unclassified row joins an hr search only
        # when its title names an HR job; for any other family an unsure row stays in.
        if rf:
            family = _family_in_scan(r[6], title_, rf == "hr")
            if family and family != rf:
                continue
        if terms:
            in_title = title_ or ""
            if not any(p.search(in_title) for p in patterns):
                continue
        if excluded:
            folded_title = (title_ or "").casefold()
            if any(x in folded_title for x in excluded):
                continue
        text = r[i_text] if i_text is not None else None
        if keep_levels is not None:
            rules = _rules_from(session, r[1], title_, r[i_rules], r[i_rules + 1], text)
            level = rules["level"]
            if level not in keep_levels:
                continue
            if junior_only and level == "unknown":
                # The posting asks for experience (2 years, experienced-hire track): not the junior end
                # whatever its title says (persona test, 2026-11-05; the bar was 3 years before).
                if rules["hire_track"] == "experienced" or (rules["min_years"] or 0) >= EXPERIENCED_YEARS:
                    continue
        if entry_level:
            if count_unstated is not None:
                # This row passes everything but the entry-level filter itself.
                if rules is None:
                    rules = _rules_from(session, r[1], title_, r[i_rules], r[i_rules + 1], text)
                if rules["entry"] is None:
                    count_unstated["entry_level_unstated"] += 1
            # The same verdict as is_entry_level, from the stored answers.
            title_level = _level_in_title(title_)
            if title_level in _NOT_ENTRY_TITLE_LEVELS:
                continue
            if rules is None:
                rules = _rules_from(session, r[1], title_, r[i_rules], r[i_rules + 1], text)
            if not _entry_verdict(title_level, rules["entry"]):
                continue
        if want_rules and rules is None:
            rules = _rules_from(session, r[1], title_, r[i_rules], r[i_rules + 1], text)
        row = ScanRow(r[:10], to_time)
        mq = _match(asked, r[i_tags], title_) if reads_skills else 1.0
        fr = freshness(_freshness_anchor(row), now)
        yield row, rank_score(mq, fr), rules


def _filter_and_rank(
    session: Session,
    skills: list[str] | None,
    remote: bool | None,
    min_salary: int | None,
    since: dt.datetime | None,
    limit: int,
    now: dt.datetime,
    required_skills: list[str] | None = None,
    currency: str | None = None,
    require_stated_salary: bool = False,
    remote_scope: str | None = None,
    role_family: str | None = None,
    offset: int = 0,
    company_ids: list[str] | None = None,
    location: str | None = None,
    title: str | list[str] | None = None,
    seniority: list[str] | None = None,
    sector: str | None = None,
    entry_level: bool = False,
    posted_within_days: int | None = None,
    title_exclude: str | list[str] | None = None,
    total_out: dict | None = None,
    skills_seen: set | None = None,
) -> list[tuple[Job, float]]:
    """The hard filter of `_scan_matches` + the FIXED sort, one page of it. Precise re-ranking
    is intentionally left to the client agent.

    Only ids and scores are kept while the live set is scanned; the postings of the page asked
    for are then loaded whole. `total_out`, when given, receives {"matched": n}: how many
    postings pass the filter, whatever the page, and with entry_level also
    "entry_level_unstated" (see `_scan`), counted in the same pass. `skills_seen`: see `_scan`.
    Ask for a page, not for everything: a caller that only needs a number uses `_count_matches`."""
    scored: list[tuple[str, float, Any]] = [
        (row.id, score, row.seq) for row, score in _scan_matches(
            session, skills, remote, min_salary, since, now,
            required_skills=required_skills, currency=currency,
            require_stated_salary=require_stated_salary, remote_scope=remote_scope,
            role_family=role_family, company_ids=company_ids, location=location, title=title,
            seniority=seniority, sector=sector, entry_level=entry_level,
            posted_within_days=posted_within_days, title_exclude=title_exclude,
            count_unstated=total_out, skills_seen=skills_seen)
    ]
    # By score, and equal scores in the order the table holds the rows in: ties fall as they
    # always did, when the scan read the table and a stable sort kept its order.
    scored.sort(key=lambda t: t[2])
    scored.sort(key=lambda t: t[1], reverse=True)
    if total_out is not None:
        total_out["matched"] = len(scored)
    page = scored[offset:offset + limit]
    by_id: dict[str, Job] = {}
    ids = [jid for jid, _, _ in page]
    for i in range(0, len(ids), SCAN_BATCH):
        chunk = ids[i:i + SCAN_BATCH]
        # A plain load: it never overwrites a change the session has not written yet.
        for job in session.execute(select(Job).where(Job.id.in_(chunk))).scalars():
            by_id[job.id] = job
    return [(by_id[jid], score) for jid, score, _ in page if jid in by_id]


def _count_matches(session: Session, *args, also: Callable[[dict], bool] | None = None, **filters) -> tuple[int, int]:
    """(postings that pass the filter, how many of those `also` is true for), keeping none of
    them. Takes what `_scan_matches` takes; `also` is asked about each posting's text rules
    (pipeline.text_rules: level, min_years, hire_track, entry)."""
    n = extra = 0
    for _, _, rules in _scan(session, *args, want_rules=also is not None, **filters):
        n += 1
        if also is not None and also(rules):
            extra += 1
    return n, extra


def search_jobs(
    session: Session,
    skills: list[str] | None = None,
    remote: bool | None = None,
    min_salary: int | None = None,
    limit: int = 20,
    now: dt.datetime | None = None,
    required_skills: list[str] | None = None,
    currency: str | None = None,
    require_stated_salary: bool = False,
    remote_scope: str | None = None,
    role_family: str | None = None,
    offset: int = 0,
    company: str | None = None,
    collapse_role_group: bool = False,
    location: str | None = None,
    title: str | list[str] | None = None,
    seniority: list[str] | None = None,
    sector: str | None = None,
    entry_level: bool = False,
    posted_within_days: int | None = None,
    title_exclude: str | list[str] | None = None,
    total_out: dict | None = None,
    skills_seen: set | None = None,
) -> list[dict]:
    """total_out: pass a dict to receive {"matched": N}, the count of every row the filters
    match before paging (the envelope=true answer, 0.8.61), and with entry_level also
    {"entry_level_unstated": N}: of the postings the same search finds WITHOUT the entry-level
    filter, how many say nothing either way about taking new graduates.
    skills_seen: pass a set to receive the requested skills the search met on a live row
    (hand it to `skill_diagnostics` as `known`)."""
    now = _now(now)
    posted_within_days = check_posted_within_days(posted_within_days)
    role_family = check_role_family(role_family)
    seniority = check_seniority(seniority)
    sector = check_sector(sector)
    # The page cap. Asking for 200 has always returned 100, and said nothing about it:
    # a reviewer pulled `company=XPeng limit=200`, got 100 of 198, and concluded the index
    # only held 100 XPeng jobs. Then a skill search surfaced two XPeng roles that were not
    # in "the full list", which reads as a consistency bug and is really the same silent
    # cut. `offset` reaches the rest, but nothing told them to page.
    if int(limit) < 1:
        # limit=0 used to return one row, which hid a client bug behind a plausible answer.
        # A negative offset still clamps to 0 (tested, deliberate): asking before the start
        # means the start.
        raise OpenHireError("ERR_BAD_PAGE", f"limit must be >= 1 (got limit={limit}).")
    limit = min(int(limit), MAX_PAGE_SIZE)
    offset = max(0, int(offset))
    company_ids = None
    if company:
        company_ids = [c.id for c in resolve_company(session, company)]
    ranked = _filter_and_rank(
        session, skills, remote, min_salary, None, limit, now,
        required_skills=required_skills, currency=currency,
        require_stated_salary=require_stated_salary, remote_scope=remote_scope,
        role_family=role_family, offset=offset, company_ids=company_ids,
        location=location, title=title, seniority=seniority, sector=sector,
        entry_level=bool(entry_level), posted_within_days=posted_within_days,
        title_exclude=title_exclude, total_out=total_out, skills_seen=skills_seen,
    )
    company_ids = {j.company_id for j, _ in ranked}
    companies = {
        c.id: c
        for c in session.execute(select(Company).where(Company.id.in_(company_ids))).scalars()
    } if company_ids else {}
    # The SAME list the ranker scored with. Passing only `skills` here meant a caller who
    # used required_skills alone got match_quality 1.0 on every row — the neutral value for
    # "nothing was requested" — while the ranking had used the required set. The number
    # shown was not the number that ordered the list.
    scored_against = list(skills or []) or list(required_skills or [])
    rows = [job_posting(j, companies.get(j.company_id), scored_against, now) for j, _ in ranked]
    if role_family:
        # An unclassified row stays in a family search (see _filter_and_rank) but must say so:
        # a warehouse posting ranked first in an "engineering" search read as a wrong filter
        # (persona nights 2026-11-16 and 11-17).
        for r in rows:
            if not r.get("role_family"):
                r["role_family_note"] = {
                    "zh": "这条还没分到岗位族，所以留在结果里；看标题自己判断是不是你要的岗位。",
                    "en": "Not yet filed under any role family, so it stays in; judge it by its title.",
                }
    if collapse_role_group:
        # Keep the highest-ranked row per group and say how many it stands for. The siblings
        # are NOT hidden state: `role_group` still identifies the group, so a caller that
        # needs every city can re-ask with collapse_role_group=false.
        seen: dict[str, dict] = {}
        counts: dict[str, int] = {}
        for r in rows:
            g = r.get("role_group") or r["job_id"]
            counts[g] = counts.get(g, 0) + 1
            seen.setdefault(g, r)
        rows = []
        for g, r in seen.items():
            r = dict(r)
            r["role_group_size"] = counts[g]
            rows.append(r)
    return rows


def skill_diagnostics(
    session: Session, skills: list[str] | None, required_skills: list[str] | None,
    known: set | None = None,
) -> tuple[list[str], dict[str, list[str]]]:
    """Which requested tags exist nowhere in the live index, and what they might have
    meant. Alias-aware: 感知 is not unknown when the index tags perception. Used on empty
    results AND on non-empty ones: a search that half-matched used to return rows and stay
    silent about the words it dropped. One pass over the live tag vocabulary, and none when
    the search names no skill (every search used to pay for it: 28,592 tag lists decoded to
    answer a question nobody had asked) or when the search itself met every requested skill
    on a live row: `known` is the set a scan filled (`_scan`, skills_seen)."""
    wanted = [t for t in {*(skills or []), *(required_skills or [])} if t]
    if known:
        # A skill the scan saw on a live row is in the vocabulary read below, whatever else
        # the search filtered on: it would pass the test there too.
        wanted = [t for t in wanted if t not in known]
    if not wanted:
        return [], {}
    vocab: set[str] = set()
    # DISTINCT: 9,084 different tag lists on 28,592 live postings (2026-12-08), and only a
    # list that differs can add a tag.
    for stored in session.execute(
        select(_as_stored(session, Job.skills)).where(Job.delisted_at.is_(None)).distinct()
    ).scalars():
        for sk in _tags(stored)[0]:
            if sk:
                vocab.add(sk)
    # Folded, or we would tell someone their tag "exists nowhere in the index" when the
    # index simply spells it with the other separator.
    lowered = {_folded_tag(v): v for v in vocab}

    unknown, suggestions = [], {}
    for tag in wanted:
        low = normalize_skill(tag)
        if expand_skill(tag) & set(lowered):
            continue  # some spelling of it exists in the index
        unknown.append(tag)
        # Substring hits first — the index tags "kubernetes operators" but not plain
        # "kubernetes", so a substring match points at the real tag where fuzzy distance
        # would not. Then difflib for genuine misspellings. Two-character tags are dropped:
        # they match almost anything and are noise to a caller.
        subs = sorted(
            (orig for lo, orig in lowered.items() if len(lo) > 2 and low in lo),
            key=lambda x: (len(x), x),
        )
        fuzzy = difflib.get_close_matches(low, [lo for lo in lowered if len(lo) > 2],
                                          n=5, cutoff=0.72)
        close: list[str] = []
        for cand in [*subs, *(lowered[f] for f in fuzzy)]:
            if cand not in close:
                close.append(cand)
        if close:
            suggestions[tag] = close[:5]
    return unknown, suggestions


# --- what counts as live (the maintainer, 2026-10-28, reports/101) ---------------------
# A posting counts as live only while the employer's own system has returned it within the
# last 30 days. When a board moves (four Greenhouse boards 404 since September), the crawl
# leaves the existing rows alone on purpose, so one bad night cannot wipe an employer, and
# those rows used to sit in every search and every published figure: 416 of them, last
# confirmed one to two months earlier. The window is measured back from the newest
# verification in the index being read, not from today's clock, so a copy of the index
# that has not been refreshed for a while is not emptied by the calendar.
STALE_AFTER_DAYS = 30


def verified_cutoff(session: Session) -> dt.datetime | None:
    """Rows verified before this are no longer counted as live; None for an empty index."""
    newest = session.scalar(select(func.max(Job.verified_at)).where(Job.delisted_at.is_(None)))
    if newest is None:
        return None
    if isinstance(newest, str):
        newest = dt.datetime.fromisoformat(newest)
    return _aware(newest) - dt.timedelta(days=STALE_AFTER_DAYS)


GET_JOB_MAX_CHARS = 20_000


def get_job(session: Session, job_id: str, now: dt.datetime | None = None,
            max_chars: int = 8_000, offset: int = 0) -> dict:
    """One posting by its job_id, with the description the index holds (reports/147: a product
    manager asked whether a 理想 posting was really product work; the text was in the index and
    no tool would hand it over, so the assistant said it could not read it).

    The row is the same shape search_jobs returns, plus `description`: the employer's own text
    as the index last read it, `max_chars` at a time from `offset`. `description_total_chars`
    and `description_next_offset` (null at the end) page through a long one. `status` says
    whether the posting is live, closed (`delisted_at`), or not confirmed by the employer's
    system in 30 days; a closed one is still returned so the user can read what they applied
    to, never as an opening. The public index keeps a closed posting's text for 30 days: after
    that the row comes back with `text_not_kept` and an empty description, which is not the
    same as a posting the employer wrote nothing for. Read-only: no fetch, no write, nothing
    about the user."""
    _assert_anonymous(job_id)
    now = _now(now)
    if not isinstance(max_chars, int) or not 1 <= max_chars <= GET_JOB_MAX_CHARS:
        raise OpenHireError("ERR_BAD_PAGE", f"max_chars must be 1 to {GET_JOB_MAX_CHARS}.")
    offset = max(0, int(offset or 0))
    job = session.get(Job, (job_id or "").strip())
    if job is None:
        raise OpenHireError(
            "ERR_JOB_NOT_FOUND",
            f"No job with id '{job_id}'. Take job_id from a search_jobs, check_watches or "
            "check_applications result; read_board rows are not in the index.")
    company = session.get(Company, job.company_id)
    row = job_posting(job, company, [], now)
    text = job.description_raw or ""
    piece = text[offset:offset + max_chars]
    end = offset + len(piece)
    cutoff = verified_cutoff(session)
    verified = _aware(job.verified_at) if job.verified_at is not None else None
    if job.delisted_at is not None:
        status = "closed"
        found = _aware(job.delisted_at).date().isoformat()
        seen = verified.date().isoformat() if verified is not None else None
        words = {"zh": (f"已下架：{f'最后一次读到是 {seen}，' if seen else ''}本索引 {found} 发现雇主系统不再返回这条岗位，"
                        "具体哪天撤下的不知道，本次查询没有重新去读。不要当作在招岗位推荐。"),
                 "en": (f"Closed: {f'last returned on {seen}; ' if seen else ''}this index found on {found} that the employer's "
                        "system no longer returned it. The day it was taken down is not known, and this call did not "
                        "read the board again. Do not offer it as an opening.")}
    elif cutoff is not None and verified is not None and verified < cutoff:
        status = "not_verified_recently"
        words = {"zh": "雇主系统超过 30 天没返回过这条，现在还在不在说不准；投之前用 refresh_index 现读一次。",
                 "en": "The employer's system has not returned this posting in over 30 days; run refresh_index before applying."}
    else:
        status = "live"
        words = live_as_of(job.verified_at, now)
    # No query here, so no match score: a 0 would read as "a poor fit".
    for k in ("rank_score", "match_quality", "matched_skills"):
        row.pop(k, None)
    out = {
        **row,
        "status": status,
        **({"status_in_words": words} if words else {}),
        "description": piece,
        "description_offset": offset,
        "description_total_chars": len(text),
        "description_next_offset": end if end < len(text) else None,
        "description_note": (
            "The employer's own text as the index last read it (verified_at). Quote it; do not "
            "add duties or requirements it does not state."
            if text else
            (row["text_not_kept"]["en"] + " Say so; do not write a description, and do not say the posting stated nothing.")
            if row.get("text_not_kept") else
            "The employer's system gave no description for this posting; say so, do not write one."),
    }
    return out


def sector_thermometer(session: Session) -> dict:
    """New postings per sector in the 30 days up to the index's newest verification, against
    the 30 days before (reports/110: "which sector is hiring more this month" was a question
    nobody could answer from a job board). Counted by the employer's own posting date, closed
    postings included, so a window is not shrunk by later closures; rows whose system reports
    no posting date are left out of both windows. Anchored to the index, not the wall clock,
    so an old snapshot is not read as a hiring freeze."""
    from .seed.sectors import SECTORS, sector_of
    newest = session.scalar(select(func.max(Job.verified_at)))
    if newest is None:
        return {}
    if isinstance(newest, str):
        newest = dt.datetime.fromisoformat(newest)
    end = _aware(newest)
    mid, start = end - dt.timedelta(days=30), end - dt.timedelta(days=60)
    out = {sec: {"last_30d": 0, "prior_30d": 0} for sec in SECTORS}
    for cid, posted in session.execute(
        select(Job.company_id, Job.posted_at).where(Job.posted_at.isnot(None))
    ):
        sec = sector_of(cid)
        if sec is None:
            continue
        p = _aware(dt.datetime.fromisoformat(posted) if isinstance(posted, str) else posted)
        if mid < p <= end:
            out[sec]["last_30d"] += 1
        elif start < p <= mid:
            out[sec]["prior_30d"] += 1
    for v in out.values():
        v["change_pct"] = round(100 * (v["last_30d"] - v["prior_30d"]) / v["prior_30d"]) if v["prior_30d"] else None
    return {"window_end": end.date().isoformat(), "by_sector": out}


def live_clause(cutoff: dt.datetime | None):
    """The SQL condition for "live": not delisted and verified inside the window."""
    if cutoff is None:
        return Job.delisted_at.is_(None)
    return (Job.delisted_at.is_(None)) & (Job.verified_at >= cutoff)


def live_employer_count(session: Session) -> int:
    """Employers with at least one live posting right now: the `employers_with_live_postings`
    figure of docs/numbers.json, computed from the index being searched. A hint used to say
    "139 employers" as literal text; it was right by accident on the day it was written and
    against rule 1 of the writing rules every day after."""
    return int(session.scalar(
        select(func.count(func.distinct(Job.company_id))).where(live_clause(verified_cutoff(session)))
    ) or 0)


def diagnose_empty_search(
    session: Session,
    skills: list[str] | None = None,
    required_skills: list[str] | None = None,
    role_family: str | None = None,
    currency: str | None = None,
    company: str | None = None,
    title: str | list[str] | None = None,
    location: str | None = None,
    seniority: list[str] | str | None = None,
    sector: str | None = None,
    entry_level: bool = False,
    posted_within_days: int | None = None,
    remote: bool | None = None,
    min_salary: int | None = None,
    require_stated_salary: bool = False,
    remote_scope: str | None = None,
    title_exclude: str | list[str] | None = None,
    now: dt.datetime | None = None,
) -> dict:
    """Explain an empty result set so the caller can tell a typo from a genuine miss.

    A bare `[]` is the same answer to two very different questions: "is anyone hiring for
    this?" and "did I spell the tag right?". A human re-reads their own command; an agent
    cannot, so it either gives up or retries the identical query. This returns the one fact
    that separates the cases — whether each requested tag exists anywhere in the live index
    — plus near-misses to retry with.

    Kept out of `search_jobs`, which always returns a list. Only the MCP boundary swaps in
    this shape, and only when the list came back empty.
    """
    def _applied() -> dict:
        # Every filter the caller sent, so an empty answer can be traced to one of them
        # (persona test, 2026-10-30: location and seniority were missing and the assistant
        # could not tell which one emptied the result).
        return {k: v for k, v in {
            "company": company, "skills": skills, "required_skills": required_skills,
            "role_family": role_family, "currency": currency,
            "title": title_terms(title) or None, "title_exclude": title_terms(title_exclude) or None,
            # The spellings `title` actually matched, so a synonym is never a surprise.
            "title_matches_any": list(dict.fromkeys(
                a for t in title_terms(title) for a in expand_title_term(t))) or None,
            "location": (location or "").strip() or None,
            "seniority": ([seniority] if isinstance(seniority, str) else seniority) or None,
            "sector": sector or None,
            "entry_level": True if entry_level else None,
            "posted_within_days": posted_within_days or None,
            # The persona test of 2026-11-03 sent remote_scope=worldwide and got it echoed
            # nowhere, so nobody could tell whether the filter had been applied.
            "remote": True if remote else None,
            "remote_scope": remote_scope or None,
            "min_salary": min_salary or None,
            "require_stated_salary": True if require_stated_salary else None,
        }.items() if v}

    # An empty INDEX explains an empty result on its own, and every other diagnosis below
    # would be actively misleading: with no rows to scan, every tag the caller asked for
    # looks "unknown" and we would tell them to fix a spelling that was never wrong. A new
    # CLI user got "no matches" for "you have no index yet" — the same failure shape we
    # keep finding elsewhere, where a missing prerequisite reads as a genuine answer.
    if not session.scalar(select(func.count()).select_from(Job)):
        return {
            "results": [],
            "matched": 0,
            "index_empty": True,
            "status": "index_empty",
            "headline": EMPTY_HEADLINES["index_empty"],
            "hint": (
                "There is no job index on this machine yet, so this is not a miss: there was "
                "nothing to search. Run `ohp bootstrap` to download the public snapshot "
                "(~55 MB, no account), or start the MCP server with `ohp serve`, which fetches "
                "it by itself on first run. "
                "本机还没有职位索引，所以这不是「没找到」，是「没得找」。跑 `ohp bootstrap` "
                "下载公开快照（约 55 MB，无需注册），或直接 `ohp serve`，服务器会自己拉。"
            ),
            "filters_applied": _applied(),
        }

    # A company that does not resolve explains the empty list by itself, and no amount of
    # tag advice helps — answer that first and stop.
    if company:
        matched = resolve_company(session, company)
        if not matched:
            known = not_indexed.lookup(company)
            if len(known) == 1:
                # Not a typo and not a gap we are unaware of: an employer we know, whose
                # portal we deliberately do not read. Say exactly that, with where to go
                # instead and what would change it, rather than the generic hint. Only
                # when exactly one entry matched: the structured answer names ONE portal
                # and ONE reason, and with several candidates it would be about the
                # first, which the caller never asked for. Several matches take the
                # generic path below with the candidates listed, so the caller re-asks.
                return {
                    "results": [],
                    "matched": 0,
                    "status": "known_not_indexed",
                    "headline": EMPTY_HEADLINES["known_not_indexed"],
                    "hint": known_not_indexed_hint(known),
                    "known_not_indexed": [e.as_dict() for e in known],
                    "unknown_companies": [company],
                    "suggestions": {},
                    "filters_applied": {
                        k: v for k, v in {
                            "company": company, "skills": skills,
                            "required_skills": required_skills,
                            "role_family": role_family, "currency": currency,
                        }.items() if v
                    },
                }
            names = sorted(
                (c.name for c in session.execute(select(Company)).scalars() if c.name),
                key=str.casefold,
            )
            close = difflib.get_close_matches(company, names, n=5, cutoff=0.55)
            if not close:
                low = company.casefold()
                close = [n for n in names if low[:3] and low[:3] in n.casefold()][:5]
            if len(known) > 1:
                # Several employers we know but do not index match this text. List them
                # and let the caller pick one; the structured answer above is per employer.
                candidates = [e.name for e in known]
                hint = (
                    f"{company!r} matches {len(known)} employers we know but deliberately do "
                    f"not index ({', '.join(candidates)}), each for a reason its own entry "
                    "states (a careers site whose job-list API requires a request signature, "
                    "or one whose security policy blocks this crawler; we treat both as "
                    "access control). Re-ask with one of them by name for its portal, reason "
                    "and employer opt-in path; dropping the company filter will not find any "
                    "of them."
                )
            else:
                candidates = close
                n = live_employer_count(session)
                hint = (
                    f"This index has no company matching {company!r}. It covers {n} "
                    f"employer{'s' if n != 1 else ''} with live postings, not the whole "
                    "market, so the company is most likely simply not indexed: "
                    + ("retry with one of unknown_companies' suggestions, or drop the company filter."
                       if close else
                       "drop the company filter to search the whole index, or check the employer "
                       "list at github.com/gzchenhao/openhire.")
                )
            return {
                "results": [],
                "matched": 0,
                "status": "unknown_company",
                "headline": EMPTY_HEADLINES["unknown_company"],
                "hint": hint,
                "unknown_companies": [company],
                "suggestions": {company: candidates} if candidates else {},
                "filters_applied": _applied(),
            }

    unknown, suggestions = skill_diagnostics(session, skills, required_skills)


    if unknown:
        # Same rule as the company hint above: point at suggestions only when there are
        # some. "Retry with one of the suggestions" next to `suggestions: {}` sent an agent
        # looking for a list that was not there.
        hint = (
            f"No live posting is tagged {unknown!r}. That tag does not exist in this index, "
            "so this is almost certainly a spelling or naming mismatch rather than a dry "
            "market: "
            + ("retry with one of the suggestions, or drop the tag."
               if any(suggestions.get(t) for t in unknown) else
               "no similar tag exists either, so drop the tag or try the English or "
               "Chinese name of the skill.")
        )
    else:
        hint = (
            "Every tag you asked for exists in the index, so the tags are fine: this "
            "combination of filters genuinely has no live match right now. Loosen one "
            "filter at a time (required_skills is the strictest — it is AND, not OR)."
        )
        if company:
            hint = (
                f"{company!r} is in the index, but none of its live postings match the rest "
                "of these filters. Drop the other filters to see everything it has open."
            )
    status = "unknown_tag" if unknown else "no_match"
    if not unknown and (location or "").strip():
        cutoff_l = verified_cutoff(session)
        if _REGION_WORD.fullmatch(location.strip()):
            # "APAC" is a region, not anything an employer types into a location field; the
            # generic "no match" sent an assistant round in circles (persona test, 2026-11-03).
            status = "unknown_location"
            hint = (
                f"{location.strip()!r} is a region, not a place employers write in a location field, so "
                "no row can match it. Search city by city (Singapore, Hong Kong, Tokyo, Sydney), or for "
                "remote roles filter with remote_scope and read eligible_regions on each row. "
                "地区词不是地点字段里的写法：按城市逐个搜，或远程岗位用 remote_scope 筛、看每条的 eligible_regions。"
            )
        elif cutoff_l is not None and not session.scalar(
                select(func.count()).where(live_clause(cutoff_l), _location_clause(location))):
            status = "unknown_location"
            hint = (
                f"No live posting's location matches {location!r} at all, so the place, not the other "
                "filters, emptied this result. Locations match the employer's own text: try the city in "
                "the other language (上海 / Shanghai), a single city rather than a province, or a region "
                "the index knows (China / 全国, Bay Area). 地点对不上：换中文或英文城市名，或写具体城市。"
            )
    relax: dict = {}
    if status == "no_match":
        # Which filter alone is hiding the matches, counted rather than guessed: the old hint
        # named required_skills as the strictest even when none was sent, and could not say
        # that a seniority filter had excluded every title that names no level.
        relax = _relax_counts(
            session, now=now, skills=skills, required_skills=required_skills, remote=remote,
            min_salary=min_salary, currency=currency, require_stated_salary=require_stated_salary,
            remote_scope=remote_scope, role_family=role_family, company=company, location=location,
            title=title, title_exclude=title_exclude, seniority=seniority, sector=sector,
            entry_level=entry_level, posted_within_days=posted_within_days,
        )
        if relax:
            hint = (hint + " " if company else "") + _relax_hint(relax)
    if company and not unknown:
        # Every posting we hold for this employer has gone unconfirmed for 30 days: its board
        # most likely moved. Say that instead of "no match", which reads as "not hiring".
        ids = [c.id for c in resolve_company(session, company)]
        cutoff = verified_cutoff(session)
        if ids and cutoff is not None:
            fresh = session.scalar(select(func.count()).where(Job.company_id.in_(ids), live_clause(cutoff))) or 0
            stale = session.scalar(select(func.count()).where(
                Job.company_id.in_(ids), Job.delisted_at.is_(None), Job.verified_at < cutoff)) or 0
            if not fresh and stale:
                status = "not_verified_recently"
                hint = (
                    f"This index holds {stale} postings for {company!r}, but the employer's own system has not "
                    f"returned them for {STALE_AFTER_DAYS} days or more, most likely because its careers board "
                    "moved; they are no longer counted as live. Check the employer's careers page directly, or "
                    "give read_board its current board URL. This says nothing about whether it is hiring."
                )
    closed = _recently_closed(session, company, title) if not unknown else []
    return {
        "results": [],
        "matched": 0,
        "status": status,
        "headline": EMPTY_HEADLINES[status],
        "hint": hint,
        "unknown_skills": unknown,
        "suggestions": suggestions,
        "filters_applied": _applied(),
        **({"relax": relax} if relax else {}),
        **({"recently_closed": closed, "recently_closed_note": dict(RECENTLY_CLOSED_NOTE)} if closed else {}),
    }


RECENTLY_CLOSED_MAX = 5
RECENTLY_CLOSED_NOTE = {
    "en": (
        "No live posting matches, but this employer's own system stopped returning the postings "
        "listed here within the last 30 days. They are taken down, not live. If one of them is "
        "the posting the user means, call check_posting with its job_id; if several fit and "
        "nothing tells them apart, say it could not be pinned down. Why a posting came down is "
        "not known."
    ),
    "zh": (
        "没有匹配的在架岗位，但这家雇主的系统在近 30 天内不再返回这里列出的岗位：它们已下架，不是在架。"
        "如果其中一条就是用户说的那个岗位，用它的 job_id 调 check_posting；有几条都像又分不出时，"
        "写明无法确认是哪一条。下架的原因查不到。"
    ),
}


def _recently_closed(session: Session, company: str | None, title: list[str] | None) -> list[dict]:
    """Postings of one employer, matching the title asked for, that its system stopped returning
    in the last 30 days (local session, 2026-12-29: an assistant given a pasted posting searched
    by company and title, found nothing live and could only say "not in the index", while the
    index held the row and the day it came down). Only for a search that names both an employer
    and a title; a range of ix_jobs_company, newest closure first."""
    terms = [t for t in (title or []) if (t or "").strip()]
    if not (company or "").strip() or not terms:
        return []
    ids = [c.id for c in resolve_company(session, company)]
    cutoff = verified_cutoff(session)
    if not ids or cutoff is None:
        return []
    rows = session.execute(
        select(Job.id, Job.title, Job.location, Job.delisted_at, Job.posted_at)
        .where(Job.company_id.in_(ids), Job.delisted_at.is_not(None), Job.delisted_at >= cutoff)
        .order_by(Job.delisted_at.desc(), Job.id)
    ).all()
    out = []
    for jid, jtitle, loc, delisted, posted in rows:
        if not title_matches(jtitle, terms):
            continue
        out.append({
            "job_id": jid, "title": jtitle, "location": loc, "status": "closed",
            "delisted_on": _aware(delisted).date().isoformat(),
            "datePosted": _aware(posted).date().isoformat() if posted else None,
        })
        if len(out) == RECENTLY_CLOSED_MAX:
            break
    return out


# A region word in the location filter: nothing an employer writes into a location field.
_REGION_WORD = re.compile(
    r"apac|emea|asia|asia[- ]pacific|europe|eu|north america|latam|americas|亚太|亞太|欧洲|歐洲|北美|亚洲|亞洲|东南亚|東南亞",
    re.I,
)

# The filters a no_match diagnosis re-counts without, one at a time, in the order they are
# most often the culprit.
_RELAXABLE = ("seniority", "location", "title", "title_exclude", "role_family", "sector", "entry_level",
              "posted_within_days", "remote_scope", "remote", "required_skills", "skills", "min_salary",
              "currency", "require_stated_salary")


def _relax_counts(session: Session, now: dt.datetime | None = None, **f) -> dict:
    """For each filter the caller set, how many live postings match with THAT filter alone
    dropped; for seniority, also how many of those name no level in the title (the rows a
    seniority filter without "unknown" hides). Counted on the index, never guessed."""
    now = _now(now)
    company_ids = None
    if f.get("company"):
        company_ids = [c.id for c in resolve_company(session, f["company"])]

    def run(also=None, **drop):
        g = {**f, **drop}
        return _count_matches(
            session, g.get("skills"), g.get("remote") or None, g.get("min_salary"), None, now,
            required_skills=g.get("required_skills"), currency=g.get("currency"),
            require_stated_salary=bool(g.get("require_stated_salary")), remote_scope=g.get("remote_scope"),
            role_family=check_role_family(g.get("role_family")), company_ids=company_ids,
            location=g.get("location"), title=g.get("title"), title_exclude=g.get("title_exclude"),
            seniority=check_seniority(g.get("seniority")), sector=check_sector(g.get("sector")),
            entry_level=bool(g.get("entry_level")), posted_within_days=g.get("posted_within_days"),
            also=also,
        )

    out: dict = {}
    for key in _RELAXABLE:
        if not f.get(key):
            continue
        no_level = (lambda rules: rules["level"] == "unknown") if key == "seniority" else None
        n, unnamed = run(also=no_level, **{key: None})
        entry = {"matches_without_it": n}
        if key == "location":
            # Dropping the place counts every country: a tester read "31 without location" as
            # 31 in China and paged through 25 in the US (persona test, 2026-11-16).
            entry["scope"] = "worldwide"
        if key == "seniority" and n:
            entry["of_which_title_names_no_level"] = unnamed
        out[key] = entry
    return out


def _relax_hint(relax: dict) -> str:
    parts_en, parts_zh = [], []
    for key, e in relax.items():
        n = e["matches_without_it"]
        extra_en = extra_zh = ""
        if key == "seniority" and e.get("of_which_title_names_no_level"):
            m = e["of_which_title_names_no_level"]
            extra_en = (f" ({m} of them name no level in the title and were excluded by the seniority "
                        "filter; add \"unknown\" to seniority to see them)")
            extra_zh = f"（其中 {m} 条标题没写级别，被职级条件排除，seniority 里加上 unknown 就能看到）"
        if key == "location":
            extra_en = " (worldwide: every country, not just the region you asked about)"
            extra_zh = "（这是全球范围，不只是你问的地区）"
        parts_en.append(f"without {key}: {n}{extra_en}")
        parts_zh.append(f"去掉 {key} 有 {n} 条{extra_zh}")
    return ("Every tag you asked for exists in the index, so the tags are fine: this combination of filters "
            "has no live match in the index right now (employers whose portals we cannot read are not in it: "
            "list_portals names them). Dropping one filter at a time: " + "; ".join(parts_en)
            + ("; required_skills is AND, every one of them must be on the row" if "required_skills" in relax else "")
            + ". 条件都认得，只是索引里现在没有岗位同时满足（招聘页读不了的雇主不在索引里，list_portals 列出它们）；逐个去掉一项：" + "；".join(parts_zh) + "。")


# The first line to show the user when a search returns nothing: which of the different
# "nothing" this is (a tester could not tell "no jobs" from "not ready" from "broken",
# reports/098). The hint below each carries the detail; the headline is fixed wording.
EMPTY_HEADLINES = {
    "index_empty": {"zh": "本机还没有岗位数据，不是没有匹配的岗位。", "en": "There is no job index on this machine yet; this is not a miss."},
    "known_not_indexed": {"zh": "这家公司的岗位在本工具读不到的招聘门户上，去它自己的招聘页看。",
                          "en": "This employer posts on a portal this tool cannot read; use its own careers page."},
    "unknown_company": {"zh": "没有匹配的岗位：索引里没有这家公司。", "en": "No match: this employer is not in the index."},
    "unknown_tag": {"zh": "没有匹配的岗位：条件里有索引认不出的词，换个写法再搜。", "en": "No match: a filter word is unknown to the index; try another spelling."},
    "not_verified_recently": {"zh": "这家公司的岗位已有 30 天以上没在雇主自己的系统里核验到（多半是招聘页搬了），不再算在架；去它的招聘页直接看。",
                              "en": "This employer's postings have not been confirmed by its own system for 30+ days (its board probably moved), so they no longer count as live; check its careers page directly."},
    "unknown_location": {"zh": "没有匹配的岗位：这个地点在索引里一条在架岗位都对不上，换中文或英文城市名、写具体城市再搜。",
                         "en": "No match: no live posting's location matches this place; try the city in the other language or a specific city."},
    "no_match": {"zh": "没有匹配的岗位：条件都认得，只是现在没有在架岗位同时满足，放宽一项再搜。",
                 "en": "No matching postings: every filter is valid, nothing live meets all of them right now; loosen one."},
}


def known_not_indexed_hint(known: list["not_indexed.NotIndexedEmployer"]) -> str:
    """One sentence a seeker can act on: where the postings actually are, why they are
    not here, and that the employer (not the seeker) holds the key to changing that."""
    first = known[0]
    if not first.employer_opt_in:
        # A former employer: nothing to send the seeker to and nobody left to opt in.
        return (
            f"{first.name} is known to us but NOT in this index: {first.reason}. "
            "It no longer has a careers portal, so do not send the user anywhere; tell them "
            "what happened. This is not a typo and dropping the company filter will not "
            "find it; see known_not_indexed[].reason."
        )
    where = (
        f"Its postings are on its own careers portal at {first.careers_url}, so send the "
        "user there directly. An assistant with a browser tool can open that portal and "
        "read the listings as a person would; OpenHire does not index, date or watch what "
        "that page shows."
        if first.careers_url else
        "We have not confirmed its careers portal URL, so do not guess one."
    )
    change = first.employer_opt_in.get("summary") or (
        "authorising the read-only Feishu open-platform scopes "
        + ", ".join(first.employer_opt_in.get("scopes", []))
    )
    return (
        f"{first.name} is known to us but deliberately NOT in this index: {first.reason} "
        f"{where} This is not a typo and dropping the company filter will not find it. "
        f"The employer can change this by {change}; see known_not_indexed[].employer_opt_in."
    )


def known_not_indexed_info(entry: "not_indexed.NotIndexedEmployer") -> dict:
    """The get_company_info shape for an employer we know but do not index.

    Deliberately NOT the indexed shape with zeros in it: there is no ghost_score_avg,
    active_jobs or median_days_open because we hold none of this employer's postings,
    and a zero there would read as a verdict on their hiring.
    """
    out = entry.as_dict()
    out.update({
        "company_id": None,
        "claimed": False,
        "hint": known_not_indexed_hint([entry]),
    })
    return out


PORTALS_NOTE = (
    "OpenHire does not read, store, date or watch these portals. Each link goes to the "
    "employer's own careers page, the same page a person opens: open it yourself, or let an "
    "assistant with a browser open it. An employer can make its postings readable here; "
    "get_company_info(<name>) says how (employer_opt_in)."
)
PORTALS_NOTE_ZH = (
    "OpenHire 不读、不存、不标日期、不盯这些门户。每个链接都通向雇主自己的招聘页，和人打开的是同一页："
    "自己点开看，或者让带浏览器的助手替你打开。雇主可以让自己的岗位在这里可读，办法见 get_company_info。"
)


def list_portals(sector: str | None = None) -> dict:
    """The link directory for blind spots: employers in this index's sectors whose postings
    sit where OpenHire cannot read them (Feishu Recruitment, BOSS直聘, own pages without a
    readable list), each with its own careers portal and what a browser shows there without
    logging in. Declarative (seed/not_indexed.py): no network, nothing stored."""
    try:
        wanted = not_indexed.parse_sector(sector)
    except ValueError:
        raise OpenHireError(
            "ERR_BAD_SECTOR",
            f"unknown sector {sector!r}; use one of {', '.join(not_indexed.SECTORS)} "
            "(or 自动驾驶 / 具身 / 大模型), or leave it out for all three",
        ) from None
    entries = not_indexed.portals(wanted)
    return {
        "@type": "PortalDirectory",
        "sector": wanted or "all",
        "count": len(entries),
        "portals": [
            {
                "name": e.name,
                "sector": e.sector,
                "sector_zh": not_indexed.SECTOR_NAMES_ZH.get(e.sector),
                "careers_url": e.careers_url,
                "ats": e.ats,
                "visible_without_login": e.visible_without_login,
                "visible_without_login_zh": e.visible_without_login_zh,
                "why_not_indexed": e.reason,
                "why_not_indexed_zh": e.reason_zh,
                "last_checked": e.last_checked,
            }
            for e in entries
        ],
        # Employers the index does read that also list postings on a portal it cannot:
        # their postings there are missing from search results, so the link matters too.
        "also_on_portals_we_cannot_read": [p.as_dict() for p in not_indexed.second_portals(wanted)],
        "note": PORTALS_NOTE,
        "note_zh": PORTALS_NOTE_ZH,
        "also": (
            "Not on this list and not in the index? read_board reads any Greenhouse, Lever, "
            "Ashby, Moka, 北森, Workable, SmartRecruiters, Workday, Rippling or Personio board live; add_employer "
            "keeps one in the user's own index."
        ),
    }


# --- company trust signals (aggregate only) ----------------------------------
def hiring_trend(session: Session, company_id: str) -> dict:
    """What this employer's own system shows over the last 60 days: postings it published in
    the 30 days up to the index's newest verification, the 30 before, and postings taken
    down in the last 30 (reports/114: seekers worried about rescinded offers and "betting on
    a headcount" asked whether a company is growing or shrinking before they sign). Counts
    only, never a forecast: a dip can be a hiring cycle, a burst can be one new office."""
    newest = session.scalar(select(func.max(Job.verified_at)))
    if newest is None:
        return {}
    if isinstance(newest, str):
        newest = dt.datetime.fromisoformat(newest)
    end = _aware(newest)
    mid, start = end - dt.timedelta(days=30), end - dt.timedelta(days=60)

    def _n(*where) -> int:
        return session.scalar(select(func.count()).select_from(Job).where(Job.company_id == company_id, *where)) or 0

    last = _n(Job.posted_at > mid, Job.posted_at <= end)
    prior = _n(Job.posted_at > start, Job.posted_at <= mid)
    down = _n(Job.delisted_at.is_not(None), Job.delisted_at > mid, Job.delisted_at <= end)
    no_date = _n(Job.posted_at.is_(None), Job.first_seen_at > mid)
    zh = (f"截至 {end.date().isoformat()}：近 30 天雇主新发 {last} 条，前 30 天 {prior} 条；"
          f"近 30 天下架 {down} 条。这是雇主系统里的数，不是对公司前景的判断。")
    en = (f"As of {end.date().isoformat()}: {last} postings published in the last 30 days, {prior} in the 30 before; "
          f"{down} taken down in the last 30. Counts from the employer's own system, not a forecast.")
    # The window ends at the index's newest read, but this employer's board may have been read
    # last weeks earlier: then "0 new, 0 taken down" can mean "not read", not "quiet" (persona
    # test, 2026-11-16: 嬴彻 last read 10-28, window to 11-16).
    own = session.scalar(select(func.max(Job.verified_at)).where(Job.company_id == company_id))
    if isinstance(own, str):
        own = dt.datetime.fromisoformat(own)
    own = _aware(own) if own is not None else None
    gap = (end - own).days if own is not None else None
    if gap is not None and gap > 2:
        zh += (f"注意：这家雇主的系统最后一次读到是 {own.date().isoformat()}，之后 {gap} 天没读到，"
               "这段时间的新发和下架没有算进来，少不等于没有。")
        en += (f" Note: this employer's system was last read on {own.date().isoformat()}, {gap} days before the window "
               "ends; postings and takedowns since then are not counted, so low numbers may just mean unread.")
    return {
        "window_end": end.date().isoformat(),
        "employer_last_read": own.date().isoformat() if own is not None else None,
        "days_unread_in_window": gap if gap and gap > 0 else 0,
        "new_last_30d": last, "new_prior_30d": prior, "delisted_last_30d": down,
        "first_seen_last_30d_without_employer_date": no_date,
        "in_words": {"zh": zh, "en": en},
    }


def _no_longer_read(company: Company) -> dict:
    """Why and since when the public index stopped reading this employer's board. Present on
    get_company_info only for a retired employer (companies.retired_at): the numbers beside
    it describe postings last read before that day, not what the employer is doing now."""
    from .seed.candidates import BOARDS_GONE

    since = _aware(company.retired_at).date().isoformat()
    gone = BOARDS_GONE.get(company.id)
    entry = not_indexed.by_id(company.id)
    if gone is not None:
        zh = (f"这家公司原来的招聘板（{gone.vendor}）已经不存在：{gone.gone_since} 起那个地址回 404，"
              f"最后一次读到岗位是 {gone.last_read}。它现在把岗位发在哪里我们还没找到，所以 {since} 起不再读取，"
              "原有岗位标为已下架（那些链接已经失效）。这不说明公司不招人了，去它官网的招聘页看。")
        en = (f"The board this employer used ({gone.vendor}) no longer exists: its address has answered 404 since "
              f"{gone.gone_since}, and the last read that returned postings was {gone.last_read}. We have not yet "
              f"found where it posts now, so this index stopped reading it on {since} and its postings are marked "
              "closed (those links are dead). That says nothing about whether the employer is hiring: look at the "
              "careers page on its own site.")
        code = "board_gone"
    elif entry is not None:
        zh = (f"公开索引 {since} 起不再读取这家公司：{entry.reason_zh}。已有的岗位记录停在最后一次读到的样子，"
              "30 天没再读到就不再算在架。")
        en = (f"The public index stopped reading this employer on {since}: {entry.reason}. The postings held are as "
              "last read, and stop counting as live once 30 days pass without a read.")
        code = "stopped_reading"
    else:
        zh = (f"公开索引 {since} 起不再读取这家公司的招聘板。已有的岗位记录停在最后一次读到的样子，"
              "30 天没再读到就不再算在架。")
        en = (f"The public index stopped reading this employer's board on {since}. The postings held are as last "
              "read, and stop counting as live once 30 days pass without a read.")
        code = "stopped_reading"
    out = {"since": since, "why": code, "zh": zh, "en": en}
    if entry is not None:
        out["portal"] = entry.as_dict()
    return out


def get_company_info(session: Session, company_id: str, now: dt.datetime | None = None) -> dict:
    company = session.get(Company, company_id)
    if company is None:
        # search_jobs takes names; this took only ids, and nothing bridged the two. Resolve
        # the same way search does, refusing to guess between several matches.
        matched = resolve_company(session, company_id)
        if len(matched) == 1:
            company = matched[0]
        elif len(matched) > 1:
            names = ", ".join(f"{c.id} ({c.name})" for c in matched[:10])
            raise OpenHireError(
                "ERR_AMBIGUOUS_COMPANY",
                f"{company_id!r} matches {len(matched)} employers: {names}. Re-ask with one id.",
            )
        else:
            known = not_indexed.lookup(company_id)
            if len(known) == 1:
                # A structured answer, not an error: the employer exists, we know their
                # portal, and we know why nothing of theirs is here. There are no trust
                # signals to report because we hold none of their postings, and every
                # aggregate field is absent rather than zero so nobody reads "0 active
                # jobs" as "not hiring".
                return known_not_indexed_info(known[0])
            if len(known) > 1:
                names = ", ".join(f"{e.id} ({e.name})" for e in known)
                raise OpenHireError(
                    "ERR_AMBIGUOUS_COMPANY",
                    f"{company_id!r} matches {len(known)} employers we know but do not "
                    f"index: {names}. Re-ask with one id.",
                )
            raise OpenHireError(
                "ERR_COMPANY_NOT_FOUND",
                f"No company with id or name matching {company_id!r}. Use the company_id "
                "from a search_jobs row, or any part of the employer's name.",
            )
    # From here on every query keys on the resolved id: a caller who typed a name got the
    # right Company row above but, until this line, zeros for its aggregates.
    company_id = company.id

    cutoff = verified_cutoff(session)
    _live = live_clause(cutoff)
    # Not delisted but not returned by the employer's system for 30 days: no longer counted
    # as live (reports/101); counted here so an employer whose board moved stays visible.
    unverified = session.scalar(
        select(func.count()).where(Job.company_id == company_id, Job.delisted_at.is_(None),
                                   Job.verified_at < cutoff)
    ) if cutoff is not None else 0
    live = select(Job).where(Job.company_id == company_id, _live)
    active_jobs = session.scalar(
        select(func.count()).select_from(live.subquery())
    ) or 0
    ghost_avg = session.scalar(
        select(func.avg(Job.ghost_score)).where(
            Job.company_id == company_id, _live
        )
    )
    # A bare ghost_score_avg of 0.87 reads as "87% of this company is fake", which is not
    # what it measures and is not something we can support. These three companions say what
    # actually drove it, so the number arrives with its own limits attached:
    #   * median_days_open — the input the score is mostly made of;
    #   * relisted_postings — 0 means the score is age ONLY, which is the evergreen case;
    #   * last_touched_reported_by_ats — False (Ashby, Lever, 北森) means we cannot tell a
    #     tended req from an abandoned one for this employer at all, so nobody should read
    #     the average as evidence of neglect.
    days_open = [
        d for (d,) in session.execute(
            select(
                func.julianday(_now(now)) - func.julianday(
                    func.coalesce(Job.posted_at, Job.first_seen_at)
                )
            ).where(Job.company_id == company_id, _live)
        ) if d is not None
    ]
    days_open.sort()
    relisted = session.scalar(
        select(func.count()).where(
            Job.company_id == company_id, _live, Job.relist_count > 0
        )
    ) or 0
    # Same rule as the per-row update_signal (see _touch_is_reported): a vendor with a
    # last-touched field of its own reports it even when no edit has happened yet.
    touch_reported = session.scalar(
        select(func.count()).where(
            Job.company_id == company_id, _live,
            Job.updated_at.is_not(None), Job.posted_at.is_not(None),
            *(() if company.ats_vendor in TOUCH_REPORTING_VENDORS
              else (Job.updated_at != Job.posted_at,)),
        )
    ) or 0
    # Same rule as the per-row `date_signal`: a row whose source reported no posting date
    # is aged from the day this index first saw it. When that is every live row of an
    # employer (Li Auto's first-party mirror carries no date at all), median_days_open is
    # a lower bound on age and not the employer's own timeline, and the caller should
    # know that before reading ghost_score_avg as anything about this employer.
    dates_missing = session.scalar(
        select(func.count()).where(
            Job.company_id == company_id, _live,
            Job.posted_at.is_(None),
        )
    ) or 0

    # Aggregate, anonymous signals ONLY — never any individual candidate data.
    # `claimed` is back, and now it means something: it is true only once an employer has
    # claimed this tenant and we verified them by corporate identity (never by payment).
    # In v0.1 this field was always false, which is a worse-than-useless trust signal, so
    # it was removed until there was a real claim path behind it.
    # `index_built_at` is when this index was last built (a batch timestamp shared across
    # companies), honestly named rather than implying a per-company crawl time.
    return {
        "company_id": company.id,
        "company": company.name,
        "ghost_score_avg": round(ghost_avg, 4) if ghost_avg is not None else None,
        # What the average is made of. A score is a question to ask this employer, never a
        # finding about them.
        "median_days_open": int(days_open[len(days_open) // 2]) if days_open else None,
        "relisted_postings": int(relisted),
        "last_touched_reported_by_ats": bool(touch_reported),
        # False means no live row carries the employer's own posting date, so every
        # days_open here counts from first sight (per-row `date_signal`), a lower bound.
        "posting_dates_reported": int(active_jobs) > int(dates_missing),
        # Present only for an employer whose roster is self-reported (ats/self_reported.py):
        # the dates above are the employer's own typing, not an ATS's system clock.
        **({"date_source": "employer_self_reported"} if company.ats_vendor == "self_reported" else {}),
        # Present only when this employer also lists postings on a portal the index cannot
        # read (seed/not_indexed.py SECOND_PORTALS): those postings are not counted above.
        **({"also_posts_on": [p.as_dict() for p in not_indexed.second_portals_for(company.id)]}
           if not_indexed.second_portals_for(company.id) else {}),
        "postings_without_reported_date": int(dates_missing),
        "active_jobs": int(active_jobs),
        # Postings the index still holds for this employer that its own system has not
        # returned for 30 days or more (the board moved, or the crawl keeps failing): not
        # counted in active_jobs and never shown by search. Nonzero is a gap in our reading,
        # not a fact about the employer.
        "unverified_over_30d": int(unverified or 0),
        "hiring_trend": hiring_trend(session, company_id),
        **({"no_longer_read": _no_longer_read(company)} if getattr(company, "retired_at", None) else {}),
        "user_added": bool(getattr(company, "user_added", False)),
        "claimed": bool(company.verified),
        "claimed_at": _aware(company.claimed_at).isoformat() if company.claimed_at else None,
        "response_sla_days": company.response_sla_days,
        "index_built_at": _aware(company.last_crawled_at).isoformat()
        if company.last_crawled_at else None,
    }


# --- watches ------------------------------------------------------------------
def _new_id(session: Session, model, pk_attr: str, prefix: str) -> str:
    for _ in range(20):
        candidate = f"{prefix}{secrets.token_hex(2)}"  # e.g. w_8a3f
        if session.get(model, candidate) is None:
            return candidate
    return f"{prefix}{secrets.token_hex(4)}"


_WATCH_FILTER_KEYS = (
    "skills", "required_skills", "remote", "role_family", "min_salary", "company", "location",
    "title", "board_url", "seniority", "sector", "entry_level", "posted_within_days", "title_exclude",
    "remote_scope",
)
# A board watch (reports/070) reads one employer's public board live on every pull, so the
# only filters that mean anything on it are the ones a live read can apply.
_BOARD_WATCH_KEYS = frozenset({"board_url", "location", "title"})
_SEEN_CAP = 5000


def _clean_filters(filters: dict[str, Any]) -> dict[str, Any]:
    """Keep only the whitelisted, non-PII filter keys, and REFUSE keys we do not know.
    A watch registered with {company: "minieye", location: "北京"} used to be accepted and
    silently became a watch on the whole index."""
    # Reject any stray PII keys defensively (red line #1) before anything else.
    leaked = set(filters) & _RESUME_KEYS
    if leaked:
        raise OpenHireError(
            "ERR_PII_NOT_ACCEPTED",
            f"Filters may not contain personal data ({', '.join(sorted(leaked))}). "
            "Only anonymous skills/remote/min_salary are stored.",
        )
    unknown = sorted(set(filters) - set(_WATCH_FILTER_KEYS))
    if unknown:
        raise OpenHireError(
            "ERR_UNKNOWN_FILTER",
            f"Unknown watch filter(s) {unknown}. A watch accepts only "
            f"{', '.join(_WATCH_FILTER_KEYS)}; anything else would be dropped and the watch "
            "would silently cover more than you asked for.",
        )
    allowed = {}
    if filters.get("company"):
        allowed["company"] = str(filters["company"]).strip()
    if filters.get("skills"):
        allowed["skills"] = [str(s).lower() for s in filters["skills"]]
    if filters.get("required_skills"):
        allowed["required_skills"] = [str(s).lower() for s in filters["required_skills"]]
    if filters.get("remote") is not None:
        allowed["remote"] = bool(filters["remote"])
    if filters.get("role_family"):
        allowed["role_family"] = check_role_family(str(filters["role_family"]))
    if filters.get("title"):
        # Stored as typed; the synonym expansion happens at match time like location.
        allowed["title"] = title_terms(filters["title"])
    if filters.get("title_exclude"):
        allowed["title_exclude"] = title_terms(filters["title_exclude"])
    if filters.get("remote_scope"):
        # A Hong Kong seeker's remote watch kept firing on US-only roles (persona test, 2026-11-06).
        rs = str(filters["remote_scope"]).strip().lower()
        if rs not in ("worldwide", "region_locked", "country_locked", "unknown"):
            raise OpenHireError("ERR_BAD_QUERY", "remote_scope is one of worldwide, region_locked, country_locked, unknown.")
        allowed["remote_scope"] = rs
    if filters.get("seniority"):
        # Validated now, expanded at match time, so a watch on "ic" also keeps a level
        # added to the alias later.
        allowed["seniority"] = check_seniority(filters["seniority"])
    if filters.get("sector"):
        allowed["sector"] = check_sector(filters["sector"])
    if filters.get("entry_level"):
        allowed["entry_level"] = True
    if filters.get("posted_within_days"):
        allowed["posted_within_days"] = check_posted_within_days(filters["posted_within_days"])
    if filters.get("min_salary") is not None:
        allowed["min_salary"] = int(filters["min_salary"])
    if filters.get("location"):
        # Stored as typed; the alias expansion happens at match time, so a watch on 广州
        # registered today also reaches a 天河区 row posted next week.
        allowed["location"] = str(filters["location"]).strip()
    if filters.get("board_url"):
        from .ats.boards import BoardNotSupported, detect_board

        url = str(filters["board_url"]).strip()
        try:
            vendor, tenant = detect_board(url)
        except BoardNotSupported as e:
            raise OpenHireError("ERR_UNSUPPORTED_BOARD", f"[{e.reason}] {e.hint}") from None
        extra = sorted(set(allowed) - _BOARD_WATCH_KEYS)
        if extra:
            raise OpenHireError(
                "ERR_BAD_QUERY",
                f"A board watch reads the employer's board live, which carries no skills, salary or "
                f"role_family: it takes only location and title. Drop {extra}, or register a separate "
                "index watch for them.",
            )
        allowed["board_url"] = url
        allowed["board"] = {"vendor": vendor, "tenant": tenant}
    return allowed


def watch_intent(
    session: Session,
    fingerprint: str,
    filters: dict[str, Any],
    now: dt.datetime | None = None,
) -> dict:
    now = _now(now)
    # A model asked for "12 random characters" writes the same ones in every conversation:
    # "#q7m2-x9kd-4tpw-r8vn" turned up in three unrelated persona runs (2026-11-04, 11-06,
    # 11-09) and the third found the second's watch under it. "new" asks the server for
    # real randomness instead; the result is as anonymous as one the client makes up.
    minted = (fingerprint or "").strip().casefold() in ("new", "auto")
    if minted:
        fingerprint = "#" + "-".join(secrets.token_hex(2) + secrets.token_hex(1) for _ in range(4))
    _assert_anonymous(fingerprint)
    clean = _clean_filters(filters or {})
    if clean.get("company"):
        # Resolve once, at registration, so an unindexed or ambiguous employer is refused
        # here instead of quietly matching nothing (or everything) every week.
        matched = resolve_company(session, clean["company"])
        if not matched:
            known = not_indexed.lookup(clean["company"])
            if known:
                # Still refused (a watch on an employer we hold nothing of would never
                # fire), but with the real reason and the portal, not "not found".
                raise OpenHireError(
                    "ERR_COMPANY_NOT_FOUND",
                    f"{known[0].name} is known but deliberately not indexed, so a watch on it "
                    f"could never match anything. {known[0].reason} "
                    + (f"Its own careers portal is {known[0].careers_url}." if known[0].careers_url
                       else "We have not confirmed its careers portal URL."),
                )
            raise OpenHireError(
                "ERR_COMPANY_NOT_FOUND",
                f"No employer in this index matches {clean['company']!r}; search_jobs with that "
                "company first to see whether it is indexed.",
            )
        if len(matched) > 1:
            names = ", ".join(f"{c.id} ({c.name})" for c in matched[:10])
            raise OpenHireError(
                "ERR_AMBIGUOUS_COMPANY",
                f"{clean['company']!r} matches {len(matched)} employers: {names}. Name one.",
            )
        clean["company"] = matched[0].name
        clean["company_ids"] = [matched[0].id]
    prior = session.execute(
        select(Watch).where(Watch.fingerprint == fingerprint, Watch.active.is_(True))
        .order_by(Watch.created_at)
    ).scalars().all()
    existing = len(prior)
    # The earlier watches under this key, briefly, so the assistant can recognise its own
    # instead of guessing (persona night 2026-11-15: told only "2 other watches", it deleted
    # the watch the user had just asked for). Only filter keys, never anything personal.
    existing_list = [
        {"watch_id": w.watch_id,
         "created_at": _aware(w.created_at).isoformat() if w.created_at else None,
         "filters": {k: v for k, v in (w.filters or {}).items() if not k.startswith("_") and k != "company_ids"}}
        for w in prior[:10]
    ]
    # A key the server issued ("new") is 4 x 6 random hex digits: a stranger cannot hold the
    # same one, so watches already under it are the caller's own.
    issued_key = minted or bool(re.fullmatch(r"#[0-9a-f]{6}(-[0-9a-f]{6}){3}", (fingerprint or "").strip()))
    # What the watch matches right now, so the assistant can say "N postings match today,
    # all of them already live" instead of letting the first check_watches pull read as
    # "N new jobs appeared" (a tester, reports/098). A board watch is read live on each
    # pull and has no standing set to count here.
    matching_now = None
    if not clean.get("board_url"):
        matching_now, _ = _count_matches(
            session, clean.get("skills"), clean.get("remote"), clean.get("min_salary"), None, now,
            required_skills=clean.get("required_skills"), role_family=clean.get("role_family"),
            company_ids=clean.get("company_ids"), location=clean.get("location"),
            title=clean.get("title"), seniority=clean.get("seniority"), sector=clean.get("sector"),
            entry_level=bool(clean.get("entry_level")), posted_within_days=clean.get("posted_within_days"),
            title_exclude=clean.get("title_exclude"), remote_scope=clean.get("remote_scope"),
        )
    watch_id = _new_id(session, Watch, "watch_id", "w_")
    session.add(
        Watch(
            watch_id=watch_id,
            fingerprint=fingerprint,
            filters=clean,
            created_at=now,
            active=True,
        )
    )
    # The fingerprint is client-owned and client-generated: the server stores it but can
    # NEVER regenerate or recover it. check_watches requires the SAME fingerprint, so the
    # client must persist it. (Red line #1: only this anonymous token is ever stored.)
    # A short tag is accepted (older clients send "#a3f9") but flagged: four characters
    # collide with strangers, and the collision notice below only fires after it has
    # already happened.
    short = len(fingerprint.strip()) < MIN_FINGERPRINT_LEN
    if clean.get("board_url"):
        next_zh = ("已保存。OpenHire 不会主动推送；下次对我说「检查一下」，我会现读这个招聘页，只列上次之后新出现和已下架的岗位。"
                   "要定时提醒，在助手里另设定时任务，到点调用 check_watches（或用内置提示词 radar_check）。")
        next_en = ("Saved. OpenHire does not push notifications; next time, say \"check my radar\" and the board is read live, "
                   "listing only what appeared or disappeared since the last check. For a scheduled reminder, set a recurring "
                   "task in your assistant that calls check_watches (or uses the built-in radar_check prompt).")
    else:
        n = matching_now or 0
        if n:
            open_zh = f"已保存条件，现在匹配 {n} 条，都是已有岗位，不是新发。"
            open_en = f"Saved. {n} posting{'s' if n != 1 else ''} match right now, all of them already live, none new."
        else:
            # "0 postings, all of them already live" read oddly (persona test, 2026-11-03).
            open_zh = "已保存条件，现在没有匹配的岗位；以后出现的会在检查时列出。"
            open_en = "Saved. Nothing matches right now; postings that appear later are listed when you check."
        next_zh = (open_zh + "OpenHire 不会主动推送；下次对我说「检查一下」，"
                   "我只列新出现的岗位（第一次检查会把现在这些先列一遍作为基线）。要定时提醒，在助手里另设定时任务，到点调用 check_watches（或用内置提示词 radar_check）。")
        next_en = (open_en + " OpenHire does not push notifications; "
                   "next time, say \"check my radar\" and only postings that appeared since are listed (the first check shows the "
                   "current set once, as the baseline). For a scheduled reminder, set a recurring task in your assistant that calls check_watches (or uses the built-in radar_check prompt).")
        # What this watch cannot see, said at registration rather than discovered on a pull
        # (persona test, 2026-11-03: a management watch silently skipped every title that
        # names no level; a 北京 watch silently skipped rows with no location text).
        levels = expand_seniority(clean.get("seniority"))
        if levels is not None and "unknown" not in levels:
            next_zh += ("职级判为 unknown 的岗位不计入这个盯岗（职级先看标题；标题没写级别时，正文明写带团队才算管理岗）；"
                        "想一并盯，把 unknown 加进 seniority。")
            next_en += (" Postings whose level is unknown are not counted by this watch (the level comes from the title; a "
                        "title naming none counts as a manager only when the text plainly gives it a team); add \"unknown\" "
                        "to seniority to include them.")
        if not clean.get("seniority") and not clean.get("entry_level"):
            next_zh += "这个盯岗没有级别条件：如果还没问用户想做个人岗还是管理岗、几年经验，现在问，再用 manage_watch 改。"
            next_en += (" This watch has no level filter: if you have not asked whether the user wants an individual-"
                        "contributor or management role and how many years they have, ask now and change it with manage_watch.")
        if clean.get("location"):
            next_zh += "没写城市的岗位不计入地点条件。"
            next_en += " Postings with no location text are not matched by the location filter."
    return {
        "watch_id": watch_id,
        "status": "active",
        "fingerprint": fingerprint,
        "matching_now": matching_now,
        "what_happens_next": {"zh": next_zh, "en": next_en},
        # Two testers who both picked "#p0ny" saw each other's watches. A collision is
        # not PII (there is none to leak) but it is someone else's intent. Say when the
        # tag was already in use so the client can pick a longer one.
        "existing_watches": int(existing),
        **({"existing_watch_list": existing_list} if existing else {}),
        **({"short_fingerprint": True} if short else {}),
        "fingerprint_notice": (
            "Persist this fingerprint yourself — the server cannot recover it. Tell the user it is "
            "their key for checking this radar later (it is not the watch_id, which only numbers this "
            "one watch) and ask them to keep it; if they already have one from before, use theirs. "
            "check_watches needs the identical fingerprint to return your matches."
            + (
                f" This fingerprint is only {len(fingerprint.strip())} characters, which is "
                "short enough to collide with a stranger's: use 12 or more random "
                "characters (e.g. '#a3f9-k2p7-x8q1') and re-register."
                if short else ""
            )
            + (
                f" This fingerprint already had {existing} active watch(es) before this one. If "
                "they are not yours, another client chose the same short tag: use a longer, "
                "random one (12+ characters) and re-register."
                if existing and short else ""
            )
            + (
                f" This key already had {existing} other active watch(es), listed in existing_watch_list. "
                "It is a server-issued random key, so they are the user's own (registered earlier with it): "
                "keep this watch and carry on; check_watches returns them all together."
                if existing and not short and issued_key else ""
            )
            + (
                f" This fingerprint already had {existing} other active watch(es), listed in "
                "existing_watch_list. If you registered them earlier in this conversation or the user "
                "gave you this key, they are the user's own: keep this watch and carry on. Only if none "
                "of them is familiar and you made the key up yourself, ask the user before changing "
                "anything; do not delete a watch the user asked for. For a fresh key, register with "
                "fingerprint \"new\"."
                if existing and not short and not issued_key else ""
            )
        ),
        **({"fingerprint_minted": True} if minted else {}),
    }


# The fields an assistant shows for one posting, without the long ones (skills, requirements,
# ghost_reason, ranking internals): a first check_watches pull of 26 postings was 68,000
# characters and the client cut it off before the second watch (persona test, 2026-11-03).
# The five protocol fields stay; the full row is one search_jobs call away.
COMPACT_KEYS = (
    "job_id", "title", "company", "location", "remote_policy", "remote_scope",
    "salary_min", "salary_max", "salary_currency", "salary_period", "salary_note", "salary_raw",
    "datePosted", "days_open", "date_source", "dates_in_words", "seniority", "seniority_basis", "requirements",
    "check_before_apply", "matched_skills", "verified_at", "source", "ghost_score",
    "response_sla_days", "apply_channel", "apply_channel_blocked", "apply_channel_note", "employer_correction",
)
COMPACT_NOTE = ("compact rows: title, company, location, pay, dates_in_words, check_before_apply, apply link; "
                "search_jobs with the job_id or company gives the full row")


_PROTOCOL_KEYS = frozenset({"verified_at", "source", "ghost_score", "response_sla_days", "apply_channel"})


WATCH_PAGE = 10


def compact_posting(row: dict) -> dict:
    """COMPACT_KEYS only, and of those only the ones that say something: a null salary, an
    empty matched_skills or a missing note is left out (the five protocol fields always stay).
    A 20-row first pull still ran to 28,000 characters with the empties in (persona test,
    2026-11-04)."""
    return {k: row[k] for k in COMPACT_KEYS
            if k in row and (k in _PROTOCOL_KEYS or row[k] not in (None, [], ""))}


def manage_watch(session: Session, fingerprint: str, action: str, watch_id: str | None = None,
                 filters: dict[str, Any] | None = None, now: dt.datetime | None = None) -> dict:
    """List, change or delete this fingerprint's watches (Howard, 2026-11-05: a user who
    tightened a watch could only add a second one, and the two kept reporting together).

    list: every active watch with its filters. update: the watch's filters are replaced; it
    becomes a new watch (new watch_id) whose first check is a fresh baseline, and the old one
    stops. delete: the watch stops for good. Only the fingerprint that registered a watch can
    touch it; a watch_id under another fingerprint reads as not found, never as someone
    else's."""
    now = _now(now)
    _assert_anonymous(fingerprint)
    act = (action or "").strip().lower()
    if act not in ("list", "update", "delete"):
        raise OpenHireError("ERR_BAD_QUERY", "action must be list, update or delete.")
    mine = list(session.execute(
        select(Watch).where(Watch.fingerprint == fingerprint, Watch.active.is_(True))).scalars())

    def show(w: Watch) -> dict:
        return {"watch_id": w.watch_id, "filters": {k: v for k, v in (w.filters or {}).items() if not k.startswith("_")},
                "created_at": _aware(w.created_at).isoformat() if w.created_at else None,
                "last_checked_at": _aware(w.last_notified_at).isoformat() if w.last_notified_at else None}

    if act == "list":
        return {"fingerprint": fingerprint, "watches": [show(w) for w in mine], "count": len(mine)}
    target = next((w for w in mine if w.watch_id == (watch_id or "").strip()), None)
    if target is None:
        raise OpenHireError(
            "ERR_WATCH_NOT_FOUND",
            f"No active watch {watch_id!r} under this fingerprint. manage_watch(action=\"list\") shows the ones it has.")
    if act == "delete":
        target.active = False
        return {"fingerprint": fingerprint, "deleted": target.watch_id, "remaining": len(mine) - 1,
                "summary": {"zh": f"已删除盯岗 {target.watch_id}，以后的检查不再包含它。",
                            "en": f"Watch {target.watch_id} deleted; later checks no longer include it."}}
    if not filters:
        raise OpenHireError("ERR_BAD_QUERY", "update needs the new filters (the whole set, as for watch_intent).")
    _clean_filters(filters)  # refuse bad filters before the old watch is stopped
    target.active = False
    session.flush()
    try:
        out = watch_intent(session, fingerprint, filters, now=now)
    except OpenHireError:
        target.active = True
        raise
    out["replaced_watch_id"] = target.watch_id
    out["what_happens_next"] = {
        "zh": f"已用新条件替换盯岗 {target.watch_id}（新编号 {out['watch_id']}）。" + out["what_happens_next"]["zh"],
        "en": f"Watch {target.watch_id} replaced with the new filters (new id {out['watch_id']}). " + out["what_happens_next"]["en"],
    }
    return out


def check_watches(session: Session, fingerprint: str, now: dt.datetime | None = None) -> dict:
    now = _now(now)
    _assert_anonymous(fingerprint)
    watches = list(
        session.execute(
            select(Watch).where(Watch.fingerprint == fingerprint, Watch.active.is_(True))
        ).scalars()
    )
    results = []
    total_new = 0
    total_baseline = 0
    for w in watches:
        # Never notified → return the current baseline (all matches). Thereafter →
        # only jobs first seen strictly after the last notification (the increment).
        since = _aware(w.last_notified_at)
        f = w.filters or {}
        if f.get("board_url"):
            entry = _check_board_watch(session, w, f, since, now)
            total_new += len(entry["new_matches"])
            total_baseline += entry.get("baseline_count") or 0
            results.append(entry)
            continue
        # Rank the WHOLE standing set, then page it. The old call asked for 20 and then
        # marked the watch notified: everything past row 20 was reported never, and on a
        # broad first pull those 20 were an alphabetical slice, not the best matches.
        # A first pull lists at most WATCH_PAGE rows: 19 compact rows still ran past the client's
        # limit (persona test, 2026-11-05). The rest is a search_jobs call away, and said so.
        page = WATCH_PAGE if since is None else MAX_PAGE_SIZE
        counted: dict = {}
        # On a first pull, the 100 after the page too: their ids are handed over below.
        ranked_more = _filter_and_rank(
            session, f.get("skills"), f.get("remote"), f.get("min_salary"), since,
            page + 100 if since is None else page, now,
            required_skills=f.get("required_skills"), role_family=f.get("role_family"),
            company_ids=f.get("company_ids"), location=f.get("location"),
            title=f.get("title"), seniority=f.get("seniority"), sector=f.get("sector"),
            entry_level=bool(f.get("entry_level")), posted_within_days=f.get("posted_within_days"),
            title_exclude=f.get("title_exclude"), remote_scope=f.get("remote_scope"),
            total_out=counted,
        )
        total_matching = counted["matched"]
        ranked = ranked_more[:page]
        company_ids = {j.company_id for j, _ in ranked}
        companies = {
            c.id: c
            for c in session.execute(
                select(Company).where(Company.id.in_(company_ids))
            ).scalars()
        } if company_ids else {}
        # Same list the ranker scored with (see search_jobs): a watch registered with only
        # required_skills would otherwise report match_quality 1.0 and no matched_skills.
        scored_against = list(f.get("skills") or []) or list(f.get("required_skills") or [])
        matches = [
            compact_posting(job_posting(j, companies.get(j.company_id), scored_against, now))
            for j, _ in ranked
        ]
        first_pull = since is None
        if first_pull:
            # The whole baseline, as each watch reports it, not the rows listed on this page:
            # the top-level 17 beside watches of 18 and 7 read as a contradiction (persona
            # nights 2026-11-09).
            total_baseline += total_matching
        else:
            total_new += len(matches)
        results.append(
            {
                "watch_id": w.watch_id,
                "since": since.isoformat() if since else None,
                # The first pull has no "since", so it returns the standing backlog rather
                # than an increment. That is intended (nobody has seen any of it yet). It
                # used to come back under new_matches with a count of 26 beside a summary
                # saying "none new" (persona test, 2026-11-03); the baseline now has its own
                # fields and new_matches is empty on a first pull.
                "is_first_pull": first_pull,
                "total_matching": total_matching,
                "truncated": total_matching > page,
                "truncation_note": (
                    f"{total_matching} postings match; showing the {page} best-ranked. "
                    + ("The rest are already live: search_jobs with the same filters and envelope=true lists them. "
                       if since is None else
                       "Narrow the watch (required_skills, company) to see the rest; the remainder is not re-reported on later pulls.")
                ) if total_matching > page else None,
                "baseline": (
                    "Everything matching this watch right now; nothing has been reported "
                    "for it before. Later pulls return only postings first seen after this "
                    "moment."
                ) if since is None else None,
                # The sentence to show the user: a first pull is a baseline of postings that
                # were already live, never "N new jobs appeared" (a tester, reports/098).
                "summary": _watch_summary(first_pull, total_matching, len(matches), since),
                "baseline_count": total_matching if first_pull else 0,
                "baseline_postings": matches if first_pull else [],
                # The baseline rows not listed above, by id, so none of them is lost: later
                # pulls report only new postings, and 6 of 16 never surfaced again (persona
                # night 2026-11-17). get_job reads any of them.
                **({"baseline_not_listed_job_ids": [j.id for j, _ in ranked_more[page:]]}
                   if first_pull and total_matching > page else {}),
                "new_matches": [] if first_pull else matches,
                "fields": COMPACT_NOTE,
            }
        )
        w.last_notified_at = now
    first = any(r.get("is_first_pull") for r in results)
    if first and total_new:
        zh_tail = f"首次检查的雷达列出的是现在已有的岗位（baseline_postings），不是新发；其余雷达新出现 {total_new} 条。"
        en_tail = (f"Watches checked for the first time list the postings already live (baseline_postings), not new ones; "
                   f"the other watches report {total_new} new posting(s).")
    elif first:
        zh_tail = "首次检查：列出的是现在已有的匹配岗位（baseline_postings），作为基线，不是新发；以后只报新增。"
        en_tail = ("First check: the postings listed (baseline_postings) are the ones already live, shown once as the "
                   "baseline, not new ones; later checks report only additions.")
    else:
        zh_tail = f"新出现 {total_new} 条。" if total_new else "没有新岗位。"
        en_tail = f"{total_new} new posting(s)." if total_new else "Nothing new."
    if not watches:
        zh_tail = "这个指纹下没有任何雷达：核对一下指纹是否抄对，或用 watch_intent 新建一个。"
        en_tail = "No watch is registered under this fingerprint: check that it was copied exactly, or register one with watch_intent."
    return {
        "fingerprint": fingerprint, "watches": len(watches), "new_matches": total_new,
        "baseline_count": total_baseline, "results": results,
        "summary": {"zh": f"{len(watches)} 个雷达。" + zh_tail, "en": f"{len(watches)} watch(es). " + en_tail},
    }


def _watch_summary(first_pull: bool, total_matching: int, shown: int, since: dt.datetime | None) -> dict:
    if first_pull:
        return {
            "zh": f"首次检查：当前匹配 {total_matching} 条（列出 {shown} 条），都是已有岗位，不是新发；以后只报新增。",
            "en": (f"First check: {total_matching} postings match today ({shown} listed), all already live, none new; "
                   "later checks report only additions."),
        }
    s = since.date().isoformat() if since else ""
    if total_matching == 0:
        return {"zh": f"自 {s} 以来没有新岗位。", "en": f"Nothing new since {s}."}
    return {"zh": f"自 {s} 以来新出现 {total_matching} 条（列出 {shown} 条）。",
            "en": f"{total_matching} posting(s) appeared since {s} ({shown} listed)."}


def _check_board_watch(session: Session, w: Watch, f: dict, since: dt.datetime | None, now: dt.datetime) -> dict:
    """One pull of a board watch (reports/070): read the board live, report what appeared
    since the last pull and what disappeared, remember what is on it now. A board that does
    not answer leaves the remembered set alone, so nothing is reported closed by accident."""
    seen: dict[str, str] = dict(f.get("_seen") or {})
    base = {"watch_id": w.watch_id, "board_url": f["board_url"], "board": f.get("board"),
            "since": since.isoformat() if since else None, "new_matches": [], "closed_since_last": []}
    try:
        board = read_board(session, url=f["board_url"], location=f.get("location"), title=f.get("title"),
                           limit=100_000, now=now)
    except OpenHireError as e:
        return {**base, "board_error": e.as_dict(), "note": "这次没有读到板，已见清单不变"}
    if not board["ok"]:
        return {**base, "board_error": {"status": board["status"], "error": board["error"]},
                "hint": board.get("hint"), "note": "板没有答复，已见清单不变，不把任何岗位报为已关闭"}
    current = {p["ats_job_id"]: p for p in board["postings"]}
    new = [p for pid, p in current.items() if pid not in seen]
    whole = board.get("complete", True)
    # Only a whole list can say a posting is gone. After a partial read nothing is reported
    # closed and nothing already seen is forgotten, so the next whole read compares against
    # everything this watch has seen (reports/166).
    closed = ([{"ats_job_id": pid, "title": title} for pid, title in seen.items() if pid not in current]
              if whole else [])
    first = since is None and not seen
    remembered = {pid: p["title"] for pid, p in current.items()}
    if not whole:
        remembered = {**seen, **remembered}
    if len(remembered) > _SEEN_CAP:
        remembered = dict(list(remembered.items())[:_SEEN_CAP])
    w.filters = {**f, "_seen": remembered}
    w.last_notified_at = now
    return {
        **base,
        "is_first_pull": first,
        "total_matching": board["total_matching"],
        "baseline_count": len(new) if first else 0,
        "baseline_postings": new[:MAX_PAGE_SIZE] if first else [],
        "new_matches": [] if first else new[:MAX_PAGE_SIZE],
        "truncated": len(new) > MAX_PAGE_SIZE,
        "closed_since_last": closed,
        **({"incomplete": board["incomplete"]} if not whole and board.get("incomplete") else {}),
        "baseline": ("Everything on this board matching the watch right now; later pulls report only "
                     "postings that appeared or disappeared since.") if first else None,
        "note": BOARD_READ_NOTE,
    }


# --- apply (refuses résumés) --------------------------------------------------
def assert_no_resume(arguments: dict[str, Any]) -> None:
    """Raise if a caller tries to push a résumé/PII/file through apply (red line #1)."""
    leaked = {k for k in arguments if k.lower() in _RESUME_KEYS}
    if leaked:
        raise OpenHireError(
            "ERR_RESUME_NEVER_TRANSMITTED",
            "A résumé never transits the server. Remove "
            f"{', '.join(sorted(leaked))}; apply only takes an anonymous fingerprint. "
            "Open apply_channel to submit as yourself.",
        )


def _assert_anonymous(value: str) -> None:
    """Fingerprint/ids must be short anonymous tokens, not crammed résumé/PII text."""
    if value is None or len(str(value)) > _MAX_ID_LEN or "\n" in str(value):
        raise OpenHireError(
            "ERR_RESUME_NEVER_TRANSMITTED",
            "This looks like résumé/PII content, which never transits the server. "
            "Pass only a short anonymous fingerprint.",
        )


def apply(
    session: Session,
    job_id: str,
    fingerprint: str,
    authorized: bool,
    now: dt.datetime | None = None,
    extra_arguments: dict[str, Any] | None = None,
) -> dict:
    now = _now(now)
    # Red line #1 — never accept a résumé/file, no matter how it's smuggled in.
    assert_no_resume(extra_arguments or {})
    _assert_anonymous(fingerprint)
    _assert_anonymous(job_id)

    if authorized is not True:
        raise OpenHireError(
            "ERR_NOT_AUTHORIZED",
            "Nothing was recorded: this needs the user's own yes to this posting. Ask them, and pass "
            "authorized=true only after they agree.",
        )

    job = session.get(Job, job_id)
    if job is None:
        raise OpenHireError("ERR_JOB_NOT_FOUND", f"No job with id '{job_id}'.")

    # Idempotent since 0.8.18 (the maintainer, 2026-10-21, closing the 09-11 tester's
    # item): the same fingerprint authorizing the same posting again gets its first receipt
    # back, not a second record. A client retry or a doubled click cannot inflate the count
    # of authorized applications, which is the only thing an employer may ever pay for.
    existing = session.execute(
        select(Application).where(Application.job_id == job.id, Application.fingerprint == fingerprint,
                                  Application.authorized.is_(True))
        .order_by(Application.created_at).limit(1)
    ).scalar_one_or_none()
    if existing is not None:
        return {
            "delivered_via": existing.delivered_via,
            "receipt_id": existing.receipt_id,
            "resume_transmitted": False,
            "apply_channel": job.apply_channel,
            "already_authorized": True,
            "first_authorized_at": existing.created_at.isoformat() if existing.created_at else None,
            "message": "Already authorized earlier; this is the original receipt, nothing new was recorded. "
                       "Open apply_channel to apply as yourself.",
        }

    receipt_id = _new_id(session, Application, "receipt_id", "r_")
    session.add(
        Application(
            receipt_id=receipt_id,
            job_id=job.id,
            fingerprint=fingerprint,
            authorized=True,
            delivered_via=DELIVERED_VIA,
            created_at=now,
        )
    )
    return {
        "delivered_via": DELIVERED_VIA,
        "receipt_id": receipt_id,
        "resume_transmitted": False,
        "apply_channel": job.apply_channel,
        "message": "Résumé never transited the server. Open apply_channel to apply as yourself.",
    }


# --- refresh one employer (throttled) ----------------------------------------
REFRESH_THROTTLE_HOURS = 6
# How many candidates an ambiguous refresh lists. Enough for any real word ("robot" hits
# 11); the hint says when the list is shorter than the match count.
MAX_AMBIGUOUS_CANDIDATES = 25


def refresh_company_index(
    session: Session,
    company: str,
    now: dt.datetime | None = None,
    throttle_hours: int = REFRESH_THROTTLE_HOURS,
) -> dict:
    """Re-crawl ONE employer's ATS on demand, at most once every `throttle_hours`.

    Why one employer and not the index: a full crawl is 20+ minutes, which no MCP client
    will wait for, and 0.4.1 already taught us what a blocking call does to a marketplace
    probe. One employer is ~1 minute.

    Why throttled: our own crawl is a weekly batch we control. Exposing refresh to callers
    turns that into "our users hammering someone else's public endpoint on our behalf", and
    the crawl-boundary rule (reports/020) is ours to keep, not to spend. The throttle is
    checked BEFORE any network call, so a throttled request costs the ATS nothing.

    Returns a dict either way — never raises for the ordinary "too soon" case, because
    "you already have fresh data" is an answer, not an error.
    """
    now = _now(now)
    matched = resolve_company(session, company)
    if not matched:
        # The same answer search_jobs and get_company_info give: an employer we know and
        # deliberately do not index is not "unknown". Round 8 got two stories for 小马智行
        # from one server, which is worse than either story alone.
        known = not_indexed.lookup(company)
        if len(known) == 1:
            record = known[0].as_dict()
            # `reason` is this tool's outcome code on every branch; the registry's prose
            # reason keeps its own key so the two never fight over one name.
            record["not_indexed_reason"] = record.pop("reason")
            return {
                "refreshed": False,
                "reason": "known_not_indexed",
                **record,
                "hint": (
                    known_not_indexed_hint(known)
                    + " There is nothing to re-crawl: no ATS of theirs is read by this index."
                ),
            }
        if len(known) > 1:
            return {
                "refreshed": False,
                "reason": "ambiguous_company",
                "candidates": [
                    {"company_id": None, "name": e.name, "indexed": False} for e in known
                ],
                "hint": (
                    f"{company!r} matches {len(known)} employers we know but deliberately do "
                    "not index; none of them can be refreshed. Re-ask with one by name to "
                    "get its portal and reason."
                ),
            }
        return {
            "refreshed": False,
            "reason": "unknown_company",
            "hint": (
                f"This index has no company matching {company!r}. It covers employers whose "
                "public ATS we crawl, not the whole market."
            ),
        }
    if len(matched) > 1:
        # Refusing is the point: a vague word must not fan out into several live crawls.
        # The count and the list must agree: "matches 11 employers" over a list of 10 was
        # one more thing a reader had to explain away.
        shown = matched[:MAX_AMBIGUOUS_CANDIDATES]
        return {
            "refreshed": False,
            "reason": "ambiguous_company",
            "candidates": [{"company_id": c.id, "name": c.name} for c in shown],
            "hint": (
                f"{company!r} matches {len(matched)} employers"
                + (f"; candidates lists the first {len(shown)}" if len(shown) < len(matched) else "")
                + ". Re-ask with one company_id; this never refreshes several at once."
            ),
        }

    target = matched[0]
    last = _aware(target.last_crawled_at) if target.last_crawled_at else None
    if last is not None:
        age_h = (now - last).total_seconds() / 3600.0
        if age_h < throttle_hours:
            nxt = last + dt.timedelta(hours=throttle_hours)
            return {
                "refreshed": False,
                "reason": "throttled",
                "company_id": target.id,
                "company": target.name,
                "last_refreshed_at": last.isoformat(),
                "next_allowed_at": nxt.isoformat(),
                "hint": (
                    f"{target.name} was refreshed {age_h:.1f}h ago; the limit is one crawl "
                    f"per {throttle_hours}h per employer. The data you already have is that "
                    "fresh — search it rather than waiting."
                ),
            }

    from .pipeline import run_ingest

    stats = run_ingest(company_ids=[target.id], respect_interval=False)
    if stats.companies_crawled == 0 and stats.companies_failed:
        # The crawl did not happen. Reporting "refreshed" here is how a stale index
        # gets published as a fresh one: every counter reads 0, which is exactly what
        # a genuinely unchanged employer looks like. Say the ATS was unreachable, and
        # say how old the data the caller still has actually is.
        return {
            "refreshed": False,
            "reason": "ats_unreachable",
            "company_id": target.id,
            "company": target.name,
            "failed_tenants": list(stats.failed_tenants),
            "last_refreshed_at": last.isoformat() if last else None,
            "data_age_days": (int((now - last).total_seconds() // 86400)
                              if last else None),
            "hint": (
                f"{target.name}'s ATS did not answer, so nothing was re-crawled. The rows "
                "you have are unchanged and carry their original verified_at - treat them "
                "as that old, not as confirmed today."
            ),
        }
    session.expire_all()
    refreshed = session.get(Company, target.id)
    new_last = _aware(refreshed.last_crawled_at) if refreshed and refreshed.last_crawled_at else now
    return {
        "refreshed": True,
        "company_id": target.id,
        "company": target.name,
        "last_refreshed_at": new_last.isoformat(),
        "next_allowed_at": (new_last + dt.timedelta(hours=throttle_hours)).isoformat(),
        "jobs_new": stats.jobs_new,
        "jobs_updated": stats.jobs_updated,
        "jobs_delisted": stats.jobs_delisted,
        "jobs_unchanged": stats.jobs_unchanged,
        "delisted": list(stats.delisted_jobs[:20]),
        "new": list(stats.new_jobs[:20]),
        "posting_dates_changed": list(stats.posting_dates_changed[:20]),
        # Present only when the employer's board stopped answering part-way through its list:
        # what was read is stored, and nothing was taken down, because a posting missing from
        # a partial list is not known to be closed.
        **({"partial_read": {
            "boards": list(stats.partial_tenants),
            "zh": "这次只读到这家招聘板的一部分：读到的岗位已更新；没读到的岗位保持原状，没有任何岗位因此被标为下架。",
            "en": ("Only part of this employer's board was read this time: the postings returned were updated, "
                   "the rest keep their state, and nothing was marked closed on the strength of a partial list."),
        }} if stats.companies_partial else {}),
        "counts_note": ("jobs_updated counts rows whose title or description changed; a row the employer "
                        "re-saved without changing either counts as unchanged, so do not read jobs_updated: 0 "
                        "as \"nobody touched these\" and do not read a recent updated_at as an edit. "
                        "`delisted` names the rows this crawl took down and `new` the rows it added (first 20 each); to "
                        "answer \"is this one still up\", look its job_id up with search_jobs after the refresh. `posting_dates_changed` "
                        "lists rows whose employer-reported posting date differs from the last crawl (was / now): "
                        "the employer's system changed it; tell the user the date moved and quote both, do not "
                        "pick one as right."),
    }


# --- claim authoring: verify a correction actually matches something ----------
def preview_claim_titles(
    session: Session, company: str, titles: list[str]
) -> dict:
    """Check each declared title against live postings BEFORE the claim is recorded.

    The failure this exists to prevent: an employer writes "机器人算法工程师", their live
    posting is "机器人算法工程师（具身方向）", the declaration matches nothing, and nobody
    ever finds out. A correction that silently does nothing is worse than no correction —
    the employer believes they have been heard.

    Matching is the same normalisation `role_group` uses, so what this reports is exactly
    what the runtime will do.
    """
    from .seed.claims import _norm

    matched = resolve_company(session, company)
    if not matched:
        return {"ok": False, "reason": "unknown_company", "company": company}
    if len(matched) > 1:
        return {"ok": False, "reason": "ambiguous_company",
                "candidates": [{"company_id": c.id, "name": c.name} for c in matched[:10]]}
    target = matched[0]

    live = list(session.execute(
        select(Job.title).where(Job.company_id == target.id, Job.delisted_at.is_(None))
    ).scalars())
    by_norm: dict[str, int] = {}
    for t in live:
        by_norm[_norm(t)] = by_norm.get(_norm(t), 0) + 1

    hits, misses = {}, []
    for raw in titles:
        n = by_norm.get(_norm(raw), 0)
        if n:
            hits[raw] = n
        else:
            misses.append(raw)

    near: dict[str, list[str]] = {}
    if misses:
        originals = sorted({t for t in live})
        for raw in misses:
            key = _norm(raw)
            subs = [t for t in originals if key and key in _norm(t)]
            fuzzy = difflib.get_close_matches(raw, originals, n=4, cutoff=0.6)
            cand: list[str] = []
            for c in [*subs, *fuzzy]:
                if c not in cand:
                    cand.append(c)
            if cand:
                near[raw] = cand[:4]

    return {
        "ok": not misses,
        "company_id": target.id,
        "company": target.name,
        "live_postings": len(live),
        "matched": hits,
        "unmatched": misses,
        "did_you_mean": near,
    }


# --- employer background checklist (reports/065) -------------------------------------
def employer_check(
    session: Session,
    company: str | None = None,
    domain: str | None = None,
    posting_text: str | None = None,
    run_network: bool = True,
    now: dt.datetime | None = None,
    job_id: str | None = None,
    message_text: str | None = None,
    applied_on: str | None = None,
    contact_email: str | None = None,
) -> dict:
    """Facts about one employer with sources and times. Never a score, never a verdict.

    Resolves `company` the way search does (id or any part of the name, either language);
    an ambiguous name is refused with the candidates rather than guessed. A company we hold
    nothing of but know (the Feishu-hosted ones, 蔚来, a ceased one) comes back with that
    record instead of a bare "not indexed". `domain` is the employer's own site; when it is
    not given it is taken from the employer's careers page only if that page is on the
    employer's domain (a Greenhouse or Moka board says nothing about the employer's domain).
    `job_id` names a posting in this index: the employer is taken from it and, unless
    `posting_text` is given, the red-flag screen runs over the posting as the index holds it
    (title and description), so an assistant can check the role it just found without
    copying text around (reports/068).
    """
    from .verify import build_checklist
    from .verify.checks import email_domain, is_public_mail, normalise_domain, own_domain_from_url

    posting_source = "user" if posting_text else None
    job_company = None
    posting_dates = None
    mail_domain = None
    if contact_email is not None:
        mail_domain = email_domain(contact_email)
        if mail_domain is None:
            raise OpenHireError("ERR_BAD_QUERY", "contact_email is one e-mail address, e.g. hr@example.com: "
                                                 "the address the other side wrote from, never the user's own.")
    if applied_on is not None:
        try:
            applied_on = dt.date.fromisoformat(str(applied_on).strip()[:10]).isoformat()
        except ValueError:
            raise OpenHireError("ERR_BAD_QUERY", "applied_on is a date written YYYY-MM-DD, e.g. 2026-12-03.")
    if job_id:
        job = session.get(Job, job_id)
        if job is None:
            raise OpenHireError("ERR_JOB_NOT_FOUND", f"No job with id '{job_id}'.")
        posting_dates = {"posted": job.posted_at.date().isoformat() if job.posted_at else None,
                         "first_seen": job.first_seen_at.date().isoformat() if job.first_seen_at else None}
        job_company = session.get(Company, job.company_id)
        company = company or job.company_id
        if posting_text is None:
            # Title on the first line, the employer's text after it (employer_check reads the
            # second part alone to tell a placeholder from a posting).
            posting_text = "\n".join(t for t in (job.title, job.description_raw or "") if t is not None) or None
            posting_source = "index" if posting_text else None
    query = {"company": company, "domain": domain, "job_id": job_id,
             "posting_text_given": bool(posting_text), "posting_text_source": posting_source,
             "contact_email_domain": mail_domain}
    if not (company or domain or mail_domain) and message_text:
        # A pasted message on its own: scan it, nothing else to look up (reports/108).
        from .verify.employer_check import text_scan_items
        items = text_scan_items(message_text=message_text)
        return {
            "@type": "MessageScan", "checks": items,
            "summary": ("对方的文字里出现了需要停下来的说法，见 checks。" if items[0]["status"] == "not_verified"
                        else "这段文字里没有出现常见的骗局说法。"),
            "next": "Ask for the company's registered full name and run check_employer(company=...) on it; "
                    "the checklist page lists the free official registries.",
            "not_a_verdict": "这是文字里出现了哪些说法的清单，不是对对方的判断。",
            "privacy": "The text was read on this machine and not stored or sent anywhere.",
        }
    if not (company or domain or mail_domain):
        raise OpenHireError("ERR_BAD_QUERY", "Give a company (name or id), a domain, a contact_email, or a pasted message_text.")
    index_facts = None
    known = None
    resolved_domain = normalise_domain(domain) if domain else None
    domain_source = "user" if resolved_domain else None
    if company:
        matched = [job_company] if job_company is not None else resolve_company(session, company)
        if len(matched) > 1:
            names = ", ".join(f"{c.id} ({c.name})" for c in matched[:10])
            raise OpenHireError(
                "ERR_AMBIGUOUS_COMPANY",
                f"{company!r} matches {len(matched)} employers: {names}. Re-ask with one id.",
            )
        if len(matched) == 1:
            index_facts = get_company_info(session, matched[0].id, now=now)
            if not resolved_domain:
                resolved_domain = own_domain_from_url(matched[0].careers_url)
                domain_source = "careers_page" if resolved_domain else None
        else:
            entries = not_indexed.lookup(company)
            if len(entries) == 1:
                known = entries[0].as_dict()
                if not resolved_domain:
                    resolved_domain = own_domain_from_url(known.get("careers_url"))
                    domain_source = "careers_page" if resolved_domain else None
    if not resolved_domain and mail_domain and not is_public_mail(mail_domain):
        # No website known: the other side's own mail domain is the one domain we have.
        resolved_domain, domain_source = mail_domain, "contact_email"
    return build_checklist(
        query=query, index_facts=index_facts, known_not_indexed=known,
        domain=resolved_domain, posting_text=posting_text, message_text=message_text, run_network=run_network,
        posting_dates=posting_dates, applied_on=applied_on,
        contact_email_domain=mail_domain, domain_source=domain_source,
    )


# --- read any employer's board on demand (reports/069) ------------------------------------
# A seeker's market is wider than this index's three sectors. Any employer whose careers
# page sits on a vendor the adapters already read can be read live for the seeker, with
# nothing stored: the same request the weekly crawl makes, once per board per
# BOARD_CACHE_TTL_MINUTES per server process so a chatty client never hammers a vendor.
BOARD_CACHE_TTL_MINUTES = 15
_BOARD_CACHE: dict[tuple[str, str], tuple[dt.datetime, Any]] = {}
BOARD_READ_NOTE = (
    "Read live from the employer's own board and not stored in this index: no skills, no "
    "ghost_score and no relist history, because those need repeated observation. datePosted "
    "and days_open are the board's own where it reports them; date_signal says when it does not."
)
BOARD_READ_PRIVACY = (
    "This read sent only the board's tenant to the vendor's public endpoint, the same request "
    "the weekly crawl makes. Nothing about you was sent, and nothing read was stored."
)


def _fetch_board(vendor: str, tenant: str):
    """One live read of a board. The network call lives in pipeline.crawler, never in this
    module (tests/test_three_nos.py: nothing in the apply path can call out)."""
    from .pipeline.crawler import fetch_board

    return fetch_board(vendor, tenant)


# Where the role itself starts in a description that opens with the company's boilerplate
# ("About Anthropic ... About the role"): the persona test of 2026-10-30 got 400 characters
# of company introduction and none of the job. The excerpt starts at the first of these.
_ROLE_START = re.compile(
    r"about (the|this) (role|position|job|team)|the role\b|the opportunity|what you('|’)ll do|what you will do"
    r"|responsibilities|your role|in this role|job description|职位描述|岗位职责|工作职责|职位职责|岗位描述|工作内容",
    re.I,
)
EXCERPT_CHARS = 400
FULL_DESCRIPTION_CHARS = 20000


def role_excerpt(text: str | None, n: int = EXCERPT_CHARS) -> str:
    """The first `n` characters of the description from where the role starts, or from the
    top when no marker is found or what follows it is too short to be the role."""
    text = (text or "").strip()
    m = _ROLE_START.search(text)
    start = m.start() if m and len(text) - m.start() >= 200 else 0
    return text[start:start + n]


def _indexed_company_for_host(session: Session, url: str):
    from urllib.parse import urlparse
    host = (urlparse(url if "//" in url else "https://" + url).hostname or "").lower().removeprefix("www.")
    if not host:
        return None
    for c in session.execute(select(Company)).scalars():
        h = (urlparse(c.careers_url or "").hostname or "").lower().removeprefix("www.")
        if h and (h == host or h.endswith("." + host) or host.endswith("." + h)):
            return c
    return None


def _board_posting(rec, now: dt.datetime, full: bool = False) -> dict:
    posted = _aware(rec.posted_at) if rec.posted_at else None
    updated = _aware(rec.updated_at) if rec.updated_at else None
    _remote = effective_remote(rec.remote_hint, rec.location, rec.description_raw)
    scope, regions = classify_remote(_remote, rec.location, rec.description_raw)
    # Calendar days, the same count job_posting uses: elapsed seconds floored to days read one
    # less than the index on the same posting (persona test, 2026-11-03).
    age_days = (now.date() - posted.date()).days if posted else None
    out = {
        "ats_job_id": rec.ats_job_id,
        "title": rec.title,
        "seniority": (_sb := seniority_basis(rec.title, rec.description_raw))["level"],
        "seniority_basis": _sb["basis"],
        **({"seniority_quote": _sb["quote"]} if _sb["quote"] else {}),
        "requirements": requirements_from_text(rec.title, rec.description_raw),
        "location": rec.location,
        "remote_policy": _remote,
        "remote_scope": scope,
        "eligible_regions": regions,
        "datePosted": posted.date().isoformat() if posted else None,
        "days_open": age_days,
        "date_signal": "ats_reported" if posted else "not_reported_by_ats",
        "dates_in_words": (
            dates_in_words(posted.date(), age_days, "board_live", None)
            if posted else
            {"zh": "这家的招聘页没有标发布日期；本次是现读，不是索引记录，所以也没有首次发现日期。",
             "en": "The employer's board shows no posting date; this was a live read, not an index record, so there is no first-seen date either."}
        ),
        "updated_at": updated.isoformat() if updated else None,
        "days_since_update": (now - updated).days if updated else None,
        "apply_channel": rec.apply_channel,
        "description_excerpt": role_excerpt(rec.description_raw),
        "description_chars": len(rec.description_raw or ""),
    }
    if full:
        out["description"] = (rec.description_raw or "")[:FULL_DESCRIPTION_CHARS]
    if rec.salary_min or rec.salary_max:
        out.update(salary_min=rec.salary_min, salary_max=rec.salary_max,
                   salary_currency=rec.salary_currency, salary_period=rec.salary_period)
    return out



# --- the user's own employers (0.8.13) ----------------------------------------------------
# The public index is a curated seed list (three sectors, one roster for everyone). A real
# search is wider than that: the employers one person targets are theirs to pick. Any
# board a vendor adapter can read goes into THIS machine's index on request, with the same
# dates, ghost_score, watches and refresh as a seeded employer; the row is flagged
# user_added so it never enters a published snapshot and survives every weekly refresh
# (pipeline/snapshot.carry_over_user_state). Nothing about the user leaves the machine:
# the vendor sees the same tenant read the weekly crawl would make.
PUBLIC_INDEX_ISSUE_URL = "https://github.com/gzchenhao/openhire/issues/new"
USER_EMPLOYER_NOTE = (
    "This employer is in the index on this machine only (user_added): search_jobs, watch_intent, "
    "refresh_index and ghost_score cover it like any seeded employer; the weekly refresh keeps it; "
    "it is never part of the public snapshot. remove_employer takes it out again."
)


def suggest_public_index_url(vendor: str, tenant: str, careers_url: str | None) -> str:
    """A prefilled GitHub issue the user can open to propose the employer for the public
    index. A link, not a request: nothing is sent unless the user opens it."""
    from urllib.parse import quote

    title = f"Add employer to the public index: {tenant} ({vendor})"
    body = (
        f"Employer board: {careers_url or ''}\n"
        f"Vendor / tenant: {vendor} / {tenant}\n"
        "Sector (AI infra / autonomous driving / embodied AI / other): \n"
        "Why it belongs in the public index: \n"
    )
    return f"{PUBLIC_INDEX_ISSUE_URL}?title={quote(title)}&body={quote(body)}"


def _default_employer_name(vendor: str, tenant: str) -> str:
    head = tenant.split("/", 1)[0]
    if vendor == "workday":
        head = head.split(".", 1)[0]
    return head


def _user_company_id(session: Session, vendor: str, tenant: str) -> str:
    base = re.sub(r"[^a-z0-9._-]+", "-", _default_employer_name(vendor, tenant).lower()).strip("-.") or vendor
    if session.get(Company, base) is None:
        return base
    alt = f"{vendor}-{base}"
    n = 2
    while session.get(Company, alt) is not None:
        alt = f"{vendor}-{base}-{n}"
        n += 1
    return alt


def add_employer(
    session: Session,
    url: str,
    name: str | None = None,
    now: dt.datetime | None = None,
    fetch=None,
) -> dict:
    """Put one employer's board into this machine's index and crawl it once, now."""
    from .ats import get_client
    from .ats.boards import BoardNotSupported, detect_board
    from .pipeline.extract import get_extractor
    from .pipeline.ingest import IngestStats, ingest_company

    now = _now(now)
    try:
        vendor, tenant = detect_board(url)
    except BoardNotSupported as e:
        raise OpenHireError("ERR_UNSUPPORTED_BOARD", f"[{e.reason}] {e.hint}") from None

    existing = session.execute(
        select(Company).where(Company.ats_vendor == vendor, Company.ats_tenant == tenant)
    ).scalars().first()
    if existing is not None:
        return {
            "added": False,
            "reason": "already_in_index",
            "company_id": existing.id,
            "company": existing.name,
            "user_added": bool(getattr(existing, "user_added", False)),
            "hint": (f"{existing.name} is already in this index as {existing.id}"
                     + (" (added by the user)." if getattr(existing, "user_added", False) else " (part of the public index).")
                     + f" search_jobs(company=\"{existing.id}\") has its postings; refresh_index re-crawls it."),
        }

    result = (fetch or _fetch_board)(vendor, tenant)
    if not result.ok:
        raise OpenHireError(
            "ERR_BOARD_UNREADABLE",
            f"{vendor}:{tenant} did not answer (HTTP {result.status}, {result.error or 'no detail'}); "
            "nothing about the employer follows from that, and nothing was added. Check the URL on the "
            "employer's careers page and try again later.",
        )

    client = get_client(vendor)
    company_id = _user_company_id(session, vendor, tenant)
    display = (name or "").strip() or _default_employer_name(vendor, tenant)
    company = Company(
        id=company_id, name=display, ats_vendor=vendor, ats_tenant=tenant,
        careers_url=client.careers_url(tenant), verified=False, user_added=True,
    )
    session.add(company)
    session.flush()
    stats = IngestStats()
    ingest_company(session, company, result, get_extractor(), stats, now=now)
    session.flush()
    return {
        "added": True,
        "company_id": company_id,
        "company": display,
        "vendor": vendor,
        "tenant": tenant,
        "careers_url": company.careers_url,
        "count_on_board": result.count,
        "jobs_indexed": stats.jobs_new,
        "user_added": True,
        "stored": "this machine's index only",
        "hint": (f"Added. search_jobs(company=\"{company_id}\") lists its postings with dates and days_open; "
                 f"watch_intent(filters={{\"company\": \"{company_id}\"}}) watches it; refresh_index re-crawls it. "
                 "Pass name= to give it a proper display name."),
        "note": USER_EMPLOYER_NOTE,
        "suggest_for_public_index": suggest_public_index_url(vendor, tenant, company.careers_url),
    }


def remove_employer(session: Session, company: str) -> dict:
    """Take a user-added employer (and its postings) out of this machine's index."""
    matched = resolve_company(session, company)
    if not matched:
        raise OpenHireError("ERR_COMPANY_NOT_FOUND", f"No employer in this index matches {company!r}.")
    if len(matched) > 1:
        names = ", ".join(f"{c.id} ({c.name})" for c in matched[:10])
        raise OpenHireError("ERR_AMBIGUOUS_COMPANY", f"{company!r} matches {len(matched)} employers: {names}. Re-ask with one id.")
    target = matched[0]
    if not getattr(target, "user_added", False):
        raise OpenHireError(
            "ERR_NOT_USER_ADDED",
            f"{target.name} ({target.id}) is part of the public index, not an employer the user added; "
            "only user-added employers can be removed here.",
        )
    n = session.execute(delete(Job).where(Job.company_id == target.id)).rowcount or 0
    session.delete(target)
    session.flush()
    return {"removed": True, "company_id": target.id, "company": target.name, "jobs_removed": int(n)}

def read_board(
    session: Session,
    url: str,
    location: str | None = None,
    title: str | list[str] | None = None,
    limit: int = 30,
    offset: int = 0,
    now: dt.datetime | None = None,
    fetch=None,
    cache_ttl_minutes: int = BOARD_CACHE_TTL_MINUTES,
    ats_job_id: str | None = None,
) -> dict:
    """Read one employer's public board live, whether or not the employer is indexed.

    With `ats_job_id`, only that posting comes back, with its whole description
    (`description`, up to FULL_DESCRIPTION_CHARS) for the user to read or summarise.

    `url` is the careers URL as the seeker pasted it; `ats.boards.detect_board` turns it
    into the (vendor, tenant) the adapter takes, or refuses it with the reason (a Feishu
    portal, Workday, a job site). The board's postings come back with the same honest date
    semantics as the index (the board's own date or `not_reported_by_ats`) and a direct
    apply link on the employer's own tenant; nothing is written to the index. A board that
    does not answer is reported as such, never as a fact about the employer.
    """
    from .ats import get_client
    from .ats.boards import BoardNotSupported, detect_board

    now = _now(now)
    try:
        vendor, tenant = detect_board(url)
    except BoardNotSupported as e:
        msg = f"[{e.reason}] {e.hint}"
        indexed = _indexed_company_for_host(session, url)
        if indexed is not None:
            # Li Auto's site is in the index through its own mirror (persona test, 2026-11-05).
            msg += (f" This employer IS in the index as {indexed.id} ({indexed.name}): use "
                    f"search_jobs(company=\"{indexed.id}\") for its postings instead.")
        raise OpenHireError("ERR_UNSUPPORTED_BOARD", msg) from None
    if limit < 1:
        raise OpenHireError("ERR_BAD_PAGE", "limit must be at least 1.")
    offset = max(0, int(offset or 0))

    key = (vendor, tenant)
    cached = _BOARD_CACHE.get(key)
    if cached and now - cached[0] < dt.timedelta(minutes=cache_ttl_minutes):
        fetched_at, result = cached
        from_cache = True
    else:
        result = (fetch or _fetch_board)(vendor, tenant)
        fetched_at, from_cache = now, False
        if result.ok:
            _BOARD_CACHE[key] = (fetched_at, result)

    company = session.execute(
        select(Company).where(Company.ats_vendor == vendor, Company.ats_tenant == tenant)
    ).scalars().first()
    out = {
        "@type": "BoardRead",
        "vendor": vendor,
        "tenant": tenant,
        "careers_url": get_client(vendor).careers_url(tenant),
        "source": "ats_public_api",
        "stored": False,
        "fetched_at": fetched_at.isoformat(timespec="seconds"),
        "from_cache": from_cache,
        "ok": bool(result.ok),
        "status": result.status,
        "error": result.error,
        # False when the board stopped answering part-way through its list (or caps the list):
        # the postings returned are real, the list is not the whole board, and a posting that
        # is missing from it is not known to be closed.
        "complete": bool(getattr(result, "complete", True)) if result.ok else False,
        **({"incomplete": {
            "reason": getattr(result, "incomplete_reason", None),
            "zh": "这次只读到这块招聘板的一部分（板中途不再答复，或它自己给列表设了上限）。读到的岗位是真的；没出现在这里的岗位不能说已下架。",
            "en": ("Only part of this board was read (it stopped answering part-way, or it caps its own list). "
                   "The postings returned are real; a posting missing from this list is not known to be closed."),
        }} if result.ok and not getattr(result, "complete", True) else {}),
        "in_index": {"company_id": company.id, "name": company.name} if company else None,
        "count_on_board": result.count if result.ok else 0,
        "total_matching": 0,
        "postings": [],
        "truncated": False,
        "note": BOARD_READ_NOTE,
        "privacy": BOARD_READ_PRIVACY,
    }
    if company:
        out["hint"] = (f"{company.name} is in this index as {company.id}: search_jobs(company=\"{company.id}\") "
                       "carries skills, ghost_score, relist history and watches for it; this live read does not.")
    else:
        out["add_to_my_index"] = (f"add_employer(url=\"{url}\") puts this board in the user's own index on this "
                                  "machine: then search_jobs, watch_intent, refresh_index and ghost_score cover it.")
        out["suggest_for_public_index"] = suggest_public_index_url(vendor, tenant, out["careers_url"])
    if not result.ok:
        out["hint"] = (f"The board did not answer (HTTP {result.status}, {result.error or 'no detail'}); "
                       "nothing about the employer follows from that. Open the careers page yourself.")
        return out

    terms = title_terms(title)
    aliases = [a.casefold() for a in location_aliases(location)] if location else []
    rows = []
    want = str(ats_job_id).strip() if ats_job_id else None
    for rec in result.records:
        if want is not None and str(rec.ats_job_id) != want:
            continue
        if aliases and not any(a in (rec.location or "").casefold() for a in aliases):
            continue
        if terms and not title_matches(rec.title, terms):
            continue
        rows.append(rec)
    rows.sort(key=lambda r: (r.posted_at is None, -_aware(r.posted_at).timestamp() if r.posted_at else 0))
    page = rows[offset:offset + limit]
    out["total_matching"] = len(rows)
    out["truncated"] = offset + len(page) < len(rows)
    out["postings"] = [_board_posting(rec, now, full=want is not None) for rec in page]
    if from_cache:
        # The board was read live within the last few minutes and this answer reuses that read
        # (persona test, 2026-11-04: "read live just now" beside from_cache: true).
        for p in out["postings"]:
            p["dates_in_words"] = {
                "zh": p["dates_in_words"]["zh"].replace("本次是现读", f"取自 {out['fetched_at']} 的现读"),
                "en": p["dates_in_words"]["en"].replace("read live just now", f"read live at {out['fetched_at']}"),
            }
    if vendor == "beisen" and "/campus" in (url or "").lower():
        # The 北森 reader takes the experienced-hire channel only; the persona asked for a campus
        # page and got the social board with nothing said (persona test, 2026-11-04).
        out["channel_note"] = {
            "zh": "这里读的是北森门户的社招栏目；校招栏目这个工具不读，请直接打开你给的校招链接看。",
            "en": "This read covers the Beisen portal's experienced-hire channel; the campus channel is not read by this tool, so open the campus link yourself.",
        }
    if want is not None and not rows:
        out["hint"] = (f"No posting with ats_job_id {want!r} is on this board now: it may have closed. "
                       "Read the board without ats_job_id to see what is open.")
    return out


# --- application tracker: an answer to "read, no reply" (reports/112) -----------
# Zhihu's most-asked young-seeker question is some form of "投了一堆简历都是已读不回，是真的在
# 招人吗?". Whether the employer will reply is not ours to know; whether the posting is still
# on the employer's own system is, and it is the half that tells a seeker when to stop
# waiting. A tracked posting is an Application row with authorized=False and
# delivered_via=TRACKED_VIA: the user applied somewhere themselves and asks us to follow
# the posting, which is not an authorization and is never counted as one.
# A withdrawn authorization (0.9.17) is a row with authorized=False and withdrawn_at set: it
# is no longer followed or counted, authorizing again writes a new receipt, and the row stays.
TRACKED_VIA = "user_tracked"
MAX_TRACKED = 200


def check_applications(
    session: Session,
    fingerprint: str,
    add_job_ids: list[str] | None = None,
    remove_job_ids: list[str] | None = None,
    withdraw_job_ids: list[str] | None = None,
    now: dt.datetime | None = None,
) -> dict:
    """The status of every posting this fingerprint applied to or asked to follow, read
    from the employer's own system: still live, closed (delisted) since, or not returned by
    the employer's system for 30 days. Facts only: a live posting may still never answer,
    and a closed one may have been filled or withdrawn; we cannot see which."""
    now = _now(now)
    _assert_anonymous(fingerprint)
    added, unknown, removed, still_authorized, withdrawn_now, nothing_to_withdraw = [], [], [], [], [], []
    mine = (Application.fingerprint == fingerprint, Application.withdrawn_at.is_(None))
    for jid in [str(j).strip() for j in (add_job_ids or []) if str(j).strip()]:
        _assert_anonymous(jid)
        if session.get(Job, jid) is None:
            unknown.append(jid)
            continue
        exists = session.execute(
            select(Application.receipt_id).where(*mine, Application.job_id == jid)
        ).first()
        if exists:
            continue
        n = session.scalar(select(func.count()).select_from(Application).where(*mine)) or 0
        if n >= MAX_TRACKED:
            raise OpenHireError("ERR_TOO_MANY", f"A fingerprint follows at most {MAX_TRACKED} postings; remove some first.")
        session.add(Application(receipt_id=_new_id(session, Application, "receipt_id", "t_"), job_id=jid,
                                fingerprint=fingerprint, authorized=False, delivered_via=TRACKED_VIA, created_at=now))
        session.flush()
        added.append(jid)
    for jid in [str(j).strip() for j in (remove_job_ids or []) if str(j).strip()]:
        rows = session.execute(select(Application).where(
            Application.fingerprint == fingerprint, Application.job_id == jid,
            Application.delivered_via == TRACKED_VIA)).scalars().all()
        for r in rows:
            session.delete(r)
        if rows:
            removed.append(jid)
        if session.execute(select(Application.receipt_id).where(
                *mine, Application.job_id == jid, Application.authorized.is_(True))).first():
            still_authorized.append(jid)
    for jid in dict.fromkeys(str(j).strip() for j in (withdraw_job_ids or []) if str(j).strip()):
        _assert_anonymous(jid)
        rows = session.execute(select(Application).where(
            *mine, Application.job_id == jid, Application.authorized.is_(True))).scalars().all()
        for r in rows:
            r.authorized, r.withdrawn_at = False, now
        (withdrawn_now if rows else nothing_to_withdraw).append(jid)
    session.flush()

    cutoff = verified_cutoff(session)
    apps = session.execute(
        select(Application).where(*mine).order_by(Application.created_at)
    ).scalars().all()
    taken_back = session.execute(
        select(Application).where(Application.fingerprint == fingerprint, Application.withdrawn_at.isnot(None))
        .order_by(Application.withdrawn_at)
    ).scalars().all()
    seen: set[str] = set()
    items, counts = [], {"open": 0, "closed": 0, "not_verified_recently": 0}
    for a in apps:
        if a.job_id in seen:
            continue
        seen.add(a.job_id)
        job = session.get(Job, a.job_id)
        if job is None:
            continue
        company = session.get(Company, job.company_id)
        since = _aware(a.created_at)
        days_since = (now - since).days if since else None
        posted = _aware(job.posted_at) if job.posted_at else None
        updated = _aware(job.updated_at) if job.updated_at else None
        if job.delisted_at is not None:
            status = "closed"
            closed = _aware(job.delisted_at).date().isoformat()
            zh = f"已从雇主系统下架（索引在 {closed} 发现），不用再等这一个了。"
            en = f"Taken off the employer's system (seen by the index on {closed}); no need to keep waiting on this one."
        elif cutoff is not None and _aware(job.verified_at) < cutoff:
            status = "not_verified_recently"
            zh = "雇主系统 30 天内没有再返回这个岗位，多半已不在招，但我们没法确认。"
            en = "The employer's system has not returned this posting for 30 days; it is probably no longer open, but we cannot confirm it."
        else:
            status = "open"
            age = f"发布日期距今 {(now - posted).days} 天" if posted else "雇主没标发布日期"
            touched = "，你记下之后雇主改动过它" if (updated and since and updated > since) else ""
            as_of = _aware(job.verified_at).date().isoformat()
            zh = f"截至 {as_of} 还在雇主系统上（{age}{touched}）。还在架不代表会回复，只说明到那天岗位没撤。"
            en = (f"Still on the employer's system as of {as_of} ({f'posted {(now - posted).days} days ago' if posted else 'no posting date from the employer'}"
                  f"{'; the employer edited it after you noted it' if touched else ''}). Live does not mean a reply is coming, only that the posting had not been withdrawn by then.")
        counts[status] += 1
        items.append({
            "job_id": job.id, "title": job.title,
            "company": company.name if company else job.company_id,
            "location": job.location,
            "kind": "authorized" if a.authorized else "tracked",
            "noted_at": since.date().isoformat() if since else None,
            "days_since_noted": days_since,
            "status": status,
            "status_in_words": {"zh": zh, "en": en},
            "verified_at": _aware(job.verified_at).isoformat() if job.verified_at else None,
            "apply_channel": job.apply_channel,
        })
    order = {"closed": 0, "not_verified_recently": 1, "open": 2}
    items.sort(key=lambda r: (order[r["status"]], -(r["days_since_noted"] or 0)))
    total = len(items)
    summary = {
        "zh": (f"你记下的 {total} 个岗位里：{counts['closed']} 个已从雇主系统下架，{counts['not_verified_recently']} 个 "
               f"30 天没再出现，{counts['open']} 个还在架。下架和长期不出现的，不用再等回复了。") if total else
              "还没有记下任何岗位。说一句「我投了这几个」，把 job_id 传给 add_job_ids 就能开始跟。",
        "en": (f"Of the {total} postings you noted: {counts['closed']} closed on the employer's system, "
               f"{counts['not_verified_recently']} not seen for 30 days, {counts['open']} still live. "
               "Stop waiting on the closed and long-unseen ones.") if total else
              "Nothing noted yet. Pass the job_ids you applied to as add_job_ids to start following them.",
    }
    extra: dict[str, Any] = {}
    if taken_back:
        extra["withdrawn"] = [{
            "job_id": a.job_id, "receipt_id": a.receipt_id,
            "authorized_on": _aware(a.created_at).date().isoformat() if a.created_at else None,
            "withdrawn_on": _aware(a.withdrawn_at).date().isoformat(),
        } for a in taken_back]
    if withdrawn_now:
        extra["withdrawn_now"] = withdrawn_now
        extra["withdrawn_note"] = {
            "zh": "授权记录已撤回，不再算作您授权过的岗位；留一条「已撤回」的记录。如果您已经在雇主网站上投了，那份投递不受影响，要撤请找雇主。",
            "en": ("The authorization is withdrawn and no longer counts as one; a record marked withdrawn is kept. "
                   "If you already applied on the employer's site, that application is unaffected: withdraw it with the employer."),
        }
    if nothing_to_withdraw:
        extra["no_authorization_to_withdraw"] = nothing_to_withdraw
    if still_authorized:
        extra["still_authorized"] = still_authorized
        extra["still_authorized_note"] = (
            "These carry the user's authorization, which remove_job_ids does not touch. If it was recorded by "
            "mistake, ask the user, then pass them as withdraw_job_ids.")
    return {
        "fingerprint": fingerprint, "summary": summary, "counts": {**counts, "total": total},
        "applications": items, "added": added, "removed": removed, "unknown_job_ids": unknown, **extra,
        "note": ("Only postings in this index can be followed (job_id from search_jobs). Whether the employer "
                 "will reply is not something any index can see; this answers whether the posting is still there."),
    }


# --- salary benchmark: what employers themselves publish (reports/118) ----------
# Pay ranges employers put on their own postings (US pay-transparency law makes most US
# ones carry one). Low and high ends are reported separately: Chinese ranges are often
# wide (19% of stated CNY ranges span 2x or more on the 2026-10-26 index), and a midpoint
# of 15K to 40K says less than "the lows sit around X, the highs around Y". Grouped by
# level as the title names it plus the years the posting asks for, never by company grade
# (P7, T9), which no two employers spell alike. A group under MIN_PEERS rows gets a count
# and no quantiles.
MIN_PEERS = 20
WIDE_RANGE_RATIO = 2.0


def _quantiles(values: list[float]) -> dict:
    v = sorted(values)
    n = len(v)

    def q(p: float) -> int:
        i = (n - 1) * p
        lo, hi = int(i), min(int(i) + 1, n - 1)
        return int(round(v[lo] + (v[hi] - v[lo]) * (i - lo)))
    return {"p25": q(0.25), "median": q(0.5), "p75": q(0.75)}


def _salaried_rows(session: Session, with_rules: bool = False, location: str | None = None) -> Iterator[tuple]:
    """(company_id, title, role_family, currency, annual_low, annual_high, text rules) for
    every live row whose stated pay we would publish, in `location` when one is given. A
    stream, read SCAN_BATCH rows at a time. The text rules (pipeline.text_rules) are None
    unless `with_rules` asks for them (only a filter on years does); they come from the
    answer stored on the row, and from the description only for a row whose stored answer
    is not today's."""
    cols = [Job.company_id, Job.title, Job.role_family, Job.salary_currency, Job.salary_min,
            Job.salary_max, Job.salary_period]
    if with_rules:
        cols += [Job.id, Job.text_rules_v, Job.text_rules, _stale_text_column()]
    stmt = select(*cols).where(
        live_clause(verified_cutoff(session)),
        (Job.salary_min.isnot(None)) | (Job.salary_max.isnot(None)),
    )
    if location:
        stmt = stmt.where(_location_clause(location))
    for row in session.execute(stmt.execution_options(yield_per=SCAN_BATCH)):
        cid, title, rf, cur, lo, hi, period = row[:7]
        lo, hi, _ = usable_salary(lo, hi, period)
        if lo is None and hi is None or not cur:
            continue
        rules = _rules_from(session, row[7], title, row[8], row[9], row[10]) if with_rules else None
        yield (cid, title or "", (rf or classify_role_family_heuristic(title or "") or "").lower() or None,
               cur.upper(), annualise(lo, period), annualise(hi, period), rules)


def salary_benchmark(
    session: Session,
    currency: str,
    role_family: str | None = None,
    seniority: list[str] | None = None,
    sector: str | None = None,
    location: str | None = None,
    title: str | list[str] | None = None,
    years_min: int | None = None,
    years_max: int | None = None,
) -> dict:
    from .seed.sectors import sector_of
    cur = (currency or "").strip().upper()
    if not cur:
        raise OpenHireError("ERR_BAD_QUERY", "currency is required (USD, CNY, GBP, EUR, CAD, ...): ranges in different currencies are never mixed.")
    rf = check_role_family(role_family)
    levels = expand_seniority(check_seniority(seniority))
    sec = check_sector(sector)
    terms = title_terms(title)
    lows, highs, companies, wide, n = [], [], set(), 0, 0
    by_years = years_min is not None or years_max is not None
    for cid, t, r, c, lo, hi, rules in _salaried_rows(session, with_rules=by_years, location=location):
        if c != cur or (rf and r != rf) or (sec and sector_of(cid) != sec):
            continue
        if levels is not None and seniority_from_title(t) not in levels:
            continue
        if terms and not title_matches(t, terms):
            continue
        if years_min is not None or years_max is not None:
            y = rules["min_years"]
            if y is None or (years_min is not None and y < years_min) or (years_max is not None and y > years_max):
                continue
        n += 1
        companies.add(cid)
        if lo is not None:
            lows.append(lo)
        if hi is not None:
            highs.append(hi)
        if lo and hi and hi >= WIDE_RANGE_RATIO * lo:
            wide += 1
    applied = {k: v for k, v in {"currency": cur, "role_family": rf, "seniority": seniority, "sector": sec,
                                 "location": location, "title": terms or None, "years_min": years_min,
                                 "years_max": years_max}.items() if v not in (None, [], "")}
    out = {
        "source": "employer_published_ranges",
        "filters_applied": applied,
        "postings": n, "employers": len(companies), "wide_ranges": wide,
        "annual_low": None, "annual_high": None,
    }
    if n >= MIN_PEERS:
        out["annual_low"] = _quantiles(lows) if len(lows) >= MIN_PEERS else None
        out["annual_high"] = _quantiles(highs) if len(highs) >= MIN_PEERS else None
    if out["annual_low"] and out["annual_high"]:
        zh = (f"{n} 条雇主自己标了薪资的在架岗位（{len(companies)} 家公司）：年薪下限中位数 {out['annual_low']['median']:,} {cur}，"
              f"上限中位数 {out['annual_high']['median']:,} {cur}；其中 {wide} 条范围宽到 2 倍以上。数字来自雇主公开标注，不是成交价。")
        en = (f"{n} live postings with employer-published pay ({len(companies)} employers): median low end {out['annual_low']['median']:,} {cur}, "
              f"median high end {out['annual_high']['median']:,} {cur}; {wide} ranges span 2x or more. Published ranges, not offers.")
    else:
        zh = (f"只有 {n} 条雇主自己标了薪资的在架岗位符合这些条件，少于 {MIN_PEERS} 条，不给分位数。中国岗位大多不标薪资，放宽条件或换币种再看。")
        en = (f"Only {n} live postings with employer-published pay match; under {MIN_PEERS}, so no quantiles. Most Chinese postings publish no pay; widen the filters.")
    out["in_words"] = {"zh": zh, "en": en}
    out["note"] = ("Annualised from monthly where the posting says so (x12; a 13th or 14th month is not added). Grouped by the level the title names and the years "
                   "the posting asks for, not by company grade. Most postings in China state no pay at all.")
    return out
