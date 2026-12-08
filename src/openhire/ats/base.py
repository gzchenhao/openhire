"""ATS client abstractions and a normalized job record.

Every vendor is read through its *public, unauthenticated* job-board endpoints. Each
client turns a vendor payload into a list of `JobRecord`s with a stable shape, so the
pipeline is vendor-agnostic downstream.

`source` for every record is `ats_public_api` — protocol field ②.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import html
import re
import threading
import weakref
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

class PerLoopSemaphore:
    """A politeness limit that holds per event loop, never across loops.

    asyncio primitives bind to the loop that first waits on them. A module-level
    `asyncio.Semaphore` shared by two `asyncio.run()` calls in one process raises "bound to a
    different event loop" in the second: `ohp ingest --seed` checks the seeds in one loop and
    crawls in another, and the crawl of 15 Hong Kong employers died that way on 2026-10-22
    (the Moka limit had bound to the seed check). Each running loop gets its own semaphore.
    """

    def __init__(self, value: int) -> None:
        self._value = value
        self._by_loop: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
        self._guard = threading.Lock()  # MCP tool calls run their loops in worker threads

    def _current(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        with self._guard:
            sem = self._by_loop.get(loop)
            if sem is None:
                sem = self._by_loop[loop] = asyncio.Semaphore(self._value)
        return sem

    async def __aenter__(self) -> None:
        await self._current().acquire()

    async def __aexit__(self, *exc_info) -> bool:
        self._current().release()
        return False


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTINL_RE = re.compile(r"\n{3,}")


# --- apply_channel resolution (protocol field ⑤) ------------------------------
# "点开就能投" is a product promise: every apply_channel MUST deep-link to the
# specific job's application. Many employers embed their ATS on their own domain
# (e.g. coreweave.com/careers/job?...&gh_jid=123) and those embeds often render a
# generic listing instead of the job — so we only trust a vendor-provided URL when it
# is on a canonical ATS host AND carries the job id in its path. Otherwise we fall back
# to a deterministically-built canonical ATS apply URL that is guaranteed to deep-link.
#
# These canonical hosts are still first-party (the employer's own ATS tenant), so this
# respects the protocol rule that apply_channel is always the employer's own endpoint.
ATS_APPLY_HOSTS: dict[str, set[str]] = {
    "greenhouse": {"boards.greenhouse.io", "job-boards.greenhouse.io"},
    "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
    "ashby": {"jobs.ashbyhq.com"},
    "moka": {"app.mokahr.com"},
    "workable": {"apply.workable.com"},
    "smartrecruiters": {"jobs.smartrecruiters.com"},
    "rippling": {"ats.rippling.com"},
    "comeet": {"www.comeet.com"},
    # First-party employer mirror, not an ATS: the apply page is the employer's own site.
    "lixiang": {"www.lixiang.com"},
    # NIO 蔚来 is a first-party employer mirror (www.nio.cn/careers/jobs), not an ATS: the
    # roster is read off the employer's own site, but the apply page for every row is on
    # the employer's Feishu Hire tenant, so that is the only host an apply link may carry.
    # www.nio.cn is where the roster is read, not where anyone applies.
    "nio": {"nio.jobs.feishu.cn"},
}

# Beisen (北森) gives every employer its own host (`<tenant>.zhiye.com`), so its canonical
# apply hosts cannot be enumerated up front the way the others can — they are derived from
# the tenant instead. See `_apply_hosts`.
# Workday likewise: every account has its own host (`<account>.<wdN>.myworkdayjobs.com`),
# and this index keys a Workday board as "<account>.<wdN>/<site>" (ats/boards.py).
_PER_TENANT_HOST: dict[str, str] = {"beisen": "{tenant}.zhiye.com", "personio": "{tenant}.jobs.personio.de", "workday": "{account}.myworkdayjobs.com"}


# A seed row can keep one place of a board instead of the whole board: "citi.wd5/2|place=hong kong"
# indexes Citi's Hong Kong postings, not its 2,000 worldwide (Howard 2026-11-17, the Hong Kong
# finance pilot, reports/151). The scope is ours, never sent to the vendor: every request and
# every link uses the tenant before the bar.
SCOPE_SEP = "|place="
PLACES: dict[str, "re.Pattern[str]"] = {
    "hong kong": re.compile(r"hong\s*kong|香港|\bhksar\b|\bhk\b|\bhkg\b|kowloon|九龍|九龙", re.I),
}


def split_scope(tenant: str) -> tuple[str, str | None]:
    """("citi.wd5/2", "hong kong") for "citi.wd5/2|place=hong kong"; (tenant, None) without one."""
    base, sep, place = (tenant or "").partition(SCOPE_SEP)
    return (base, place.strip().casefold() or None) if sep else (tenant, None)


def base_tenant(tenant: str) -> str:
    return split_scope(tenant)[0]


def place_matches(place: str, location: str | None) -> bool:
    pat = PLACES.get(place)
    if pat is None:
        raise ValueError(f"unknown place scope {place!r}; known: {sorted(PLACES)}")
    return bool(location) and bool(pat.search(location))


def workday_host(tenant: str) -> str:
    """`nvidia.wd5/NVIDIAExternalCareerSite` -> `nvidia.wd5.myworkdayjobs.com`."""
    return base_tenant(tenant).split("/", 1)[0].lower() + ".myworkdayjobs.com"


def _apply_hosts(vendor: str, tenant: str) -> set[str]:
    """Canonical apply hosts for a vendor, including per-tenant ones."""
    tenant = base_tenant(tenant)
    hosts = set(ATS_APPLY_HOSTS.get(vendor, set()))
    if vendor == "workday":
        hosts.add(workday_host(tenant))
        return hosts
    pattern = _PER_TENANT_HOST.get(vendor)
    if pattern:
        hosts.add(pattern.format(tenant=tenant).lower())
    return hosts


def apply_url_is_trusted(
    url: str | None, vendor: str | None = None, extra_hosts: "Iterable[str]" = ()
) -> bool:
    """Is this URL one we will hand to an agent, or open in the user's browser?

    `resolve_apply_channel` already only BUILDS canonical URLs, but nothing re-checked a
    URL that was already stored, and `ohp apply` calls webbrowser.open on it. That is the
    one place where third-party text becomes an action on the user's machine: the string
    comes from an employer's ATS response, and we were opening it unexamined.

    Nothing has ever failed this check (18 distinct hosts across 16,261 live rows on
    2026-09-20, all of them ATS vendors). It exists so that the day one does, it fails
    closed instead of silently launching a browser.

    Matching is deliberately strict: scheme must be https, and the host must equal a
    known host or be a subdomain of a per-tenant domain. A suffix test alone would accept
    `evil-zhiye.com`, and a substring test would accept `zhiye.com.attacker.net`.
    """
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    known = {h for hosts in ATS_APPLY_HOSTS.values() for h in hosts}
    if vendor:
        known = set(ATS_APPLY_HOSTS.get(vendor, set()))
    if host in known:
        return True
    # An employer's own domain, passed by the caller for a self-reported roster
    # (ats/self_reported.py): the bare domain and its subdomains, nothing else.
    for d in extra_hosts:
        d = (d or "").lower()
        if d and (host == d or host.endswith("." + d)):
            return True
    for pattern in _PER_TENANT_HOST.values():
        domain = pattern.split(".", 1)[1].lower()  # "{tenant}.zhiye.com" -> "zhiye.com"
        if host == domain or host.endswith("." + domain):
            return True
    return False


@dataclass
class ApplyResolution:
    url: str
    used_fallback: bool  # True when we replaced the vendor URL with a canonical one
    is_embed: bool       # True when the vendor URL was an employer self-hosted embed


def canonical_apply_url(vendor: str, tenant: str, ats_job_id: str) -> str:
    """A deterministic, deep-linking application URL on the employer's ATS tenant.

    Greenhouse uses the hosted application form (`/embed/job_app`) rather than the job
    page, because some tenants configure their hosted job page to redirect back to a
    (broken) employer embed — the application form is never hijacked that way.
    """
    tenant = base_tenant(tenant)
    if vendor == "greenhouse":
        return f"https://boards.greenhouse.io/embed/job_app?for={tenant}&token={ats_job_id}"
    if vendor == "lever":
        region, site = ("eu.", tenant[3:]) if tenant.startswith("eu.") else ("", tenant)
        return f"https://jobs.{region}lever.co/{site}/{ats_job_id}"
    if vendor == "ashby":
        return f"https://jobs.ashbyhq.com/{tenant}/{ats_job_id}"
    if vendor == "beisen":
        # The employer's own Beisen-hosted job page, which carries the 申请 button.
        return f"https://{tenant}.zhiye.com/social/detail?jobAdId={ats_job_id}"
    if vendor == "moka":
        # `tenant` is already "<org>/<siteId>". The portal is a hash-routed SPA, so the
        # job id lives in the fragment — the path form 404s.
        return f"https://app.mokahr.com/apply/{tenant}#/job/{ats_job_id}"
    if vendor == "workable":
        # The hosted job page on apply.workable.com; the shortcode is the job id.
        return f"https://apply.workable.com/{tenant}/j/{ats_job_id}/"
    if vendor == "smartrecruiters":
        # The posting page on the employer's SmartRecruiters tenant, which carries the apply button.
        return f"https://jobs.smartrecruiters.com/{tenant}/{ats_job_id}"
    if vendor == "personio":
        # The posting page on the employer's Personio careers site, which carries the apply form.
        return f"https://{tenant}.jobs.personio.de/job/{ats_job_id}"
    if vendor == "rippling":
        # The posting page on the employer's Rippling board, which carries the apply button.
        return f"https://ats.rippling.com/{tenant}/jobs/{ats_job_id}"
    if vendor == "comeet":
        # The API gives every posting its own hosted page (url_comeet_hosted_page), which
        # is what normally passes the check above. Its path carries a title slug we cannot
        # rebuild, so the fallback is the employer's Comeet board, never a guessed link.
        # The tenant is "<slug>/<uid>/<token>"; the token stays out of the link.
        slug, uid = tenant.split("/")[:2]
        return f"https://www.comeet.com/jobs/{slug}/{uid}"
    if vendor == "lixiang":
        # Li Auto's own job page, which carries the 立即申请 button. `tenant` is the board
        # (social); the page URL does not vary by board.
        return f"https://www.lixiang.com/employ/detail/{ats_job_id}.html"
    if vendor == "nio":
        # The job's page on NIO's Feishu Hire tenant, which carries the 投递 button. The
        # mirror publishes this URL as http://; the host 301s to https, so build it there.
        return f"https://nio.jobs.feishu.cn/index/position/detail/{ats_job_id}"
    if vendor == "workday":
        # Workday's deep link needs the posting's own path (ats/workday.py passes it as the
        # vendor URL, so this fallback is rarely used): the site searched for the req id
        # always lands on the employer's own board with that one posting listed.
        site = tenant.split("/", 1)[1] if "/" in tenant else ""
        return f"https://{workday_host(tenant)}/{site}?q={ats_job_id}"
    raise ValueError(f"unknown vendor: {vendor!r}")


def resolve_apply_channel(
    vendor: str, tenant: str, ats_job_id: str, vendor_url: str | None
) -> ApplyResolution:
    """Choose a guaranteed-deep-linking apply_channel (see module note above)."""
    tenant = base_tenant(tenant)
    hosts = _apply_hosts(vendor, tenant)
    canonical = canonical_apply_url(vendor, tenant, ats_job_id)

    if vendor_url:
        parsed = urlparse(vendor_url)
        host = (parsed.netloc or "").lower()
        # Trust only an https URL on a canonical ATS host that carries the job id in the
        # path. The scheme check keeps this in step with `apply_url_is_trusted`: NIO's
        # mirror publishes http:// links, and storing one would fail that check at apply
        # time, so a plain-http vendor URL falls through to the canonical https form.
        if (
            parsed.scheme == "https"
            and host in hosts
            and ats_job_id in (parsed.path or "") + (parsed.query or "")
        ):
            return ApplyResolution(url=vendor_url, used_fallback=False, is_embed=False)
        # A non-ATS host = an employer self-hosted embed; treat as unreliable.
        is_embed = bool(host) and host not in hosts
        return ApplyResolution(url=canonical, used_fallback=True, is_embed=is_embed)

    return ApplyResolution(url=canonical, used_fallback=True, is_embed=False)


def html_to_text(raw: str | None) -> str:
    """Best-effort HTML → readable plain text (also used for content hashing).

    Greenhouse returns entity-encoded HTML (``&lt;div&gt;``) while Ashby returns real
    HTML, so we unescape *first*, then translate block tags, then strip remaining tags.
    """
    if not raw:
        return ""
    text = html.unescape(raw)
    text = text.replace("</p>", "\n\n").replace("<br>", "\n").replace("<br/>", "\n")
    text = text.replace("<br />", "\n").replace("</li>", "\n").replace("<li>", "• ")
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)  # second pass for doubly-encoded entities
    text = _WS_RE.sub(" ", text)
    text = _MULTINL_RE.sub("\n\n", text)
    return text.strip()


@dataclass
class JobRecord:
    """Vendor-neutral job as pulled from a public ATS endpoint."""

    ats_job_id: str
    title: str
    description_raw: str
    apply_channel: str  # protocol field ⑤ — always the employer's own apply URL
    location: str | None = None
    remote_hint: str | None = None  # remote|hybrid|onsite|unknown from ATS-native fields
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    # The period the ATS quotes pay in. Western boards quote annual; Chinese portals
    # quote 月薪, so their clients override this to "monthly".
    salary_period: str = "annual"
    posted_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None


@dataclass
class FetchResult:
    """Outcome of hitting one tenant. `ok` gates whether the tenant is valid."""

    ok: bool
    status: int
    records: list[JobRecord] = field(default_factory=list)
    error: str | None = None
    # False when the board's list stopped part-way: a refusal or an error after the first
    # pages, or a cap the board puts on its own list. The records are real, but a posting
    # that is missing from them is NOT known to be closed, so nothing downstream may read
    # absence as closure (ingest skips its delist pass, a watched board reports nothing as
    # closed). Found 2026-12-08 (reports/166): Workday answered 429 after NVIDIA's first
    # pages three weeks running, the partial list came back as a whole one, and ingest
    # marked about 2,100 postings closed that the employer had never taken down.
    complete: bool = True
    incomplete_reason: str | None = None

    @property
    def count(self) -> int:
        return len(self.records)


class ATSClient(ABC):
    vendor: str = ""

    @abstractmethod
    def endpoint(self, tenant: str) -> str:
        """Public API URL for a tenant."""

    @abstractmethod
    def careers_url(self, tenant: str) -> str:
        """Human-facing job board URL for a tenant."""

    @abstractmethod
    def parse(self, payload, tenant: str) -> list[JobRecord]:
        """Turn a decoded JSON payload into JobRecords for a given tenant."""

    def resolve_apply(self, tenant: str, ats_job_id: str, vendor_url: str | None) -> str:
        """Resolve a guaranteed-deep-linking apply_channel for a job."""
        return resolve_apply_channel(self.vendor, tenant, ats_job_id, vendor_url).url

    async def fetch(self, client: httpx.AsyncClient, tenant: str) -> FetchResult:
        """Fetch + validate a tenant. A tenant is valid only on HTTP 200 with a
        well-formed jobs array (README: 请求 200 且返回 jobs 数组才入库)."""
        url = self.endpoint(tenant)
        try:
            resp = await client.get(url)
        except httpx.HTTPError as exc:
            return FetchResult(ok=False, status=0, error=f"{type(exc).__name__}: {exc}")

        if resp.status_code != 200:
            return FetchResult(ok=False, status=resp.status_code, error="non-200")

        try:
            payload = resp.json()
        except ValueError:
            return FetchResult(ok=False, status=200, error="non-json body")

        if not self._has_jobs_array(payload):
            return FetchResult(ok=False, status=200, error="no jobs array")

        try:
            records = self.parse(payload, tenant)
        except Exception as exc:  # a malformed record set should not kill the crawl
            return FetchResult(ok=False, status=200, error=f"parse error: {exc}")

        return FetchResult(ok=True, status=200, records=records)

    @staticmethod
    @abstractmethod
    def _has_jobs_array(payload) -> bool:
        ...


def _epoch_ms_to_dt(ms) -> dt.datetime | None:
    if not ms:
        return None
    try:
        return dt.datetime.fromtimestamp(int(ms) / 1000, tz=dt.timezone.utc)
    except (ValueError, OSError, TypeError):
        return None


def _iso_to_dt(s) -> dt.datetime | None:
    if not s or not isinstance(s, str):
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    # Store the instant in UTC. SQLite keeps no offset, so "13:43:14-04:00" came back as
    # 13:43:14 UTC, four hours early, and read_board and search_jobs then disagreed on the
    # same posting's updated_at (persona test, 2026-11-03).
    return d.astimezone(dt.timezone.utc) if d.tzinfo else d
