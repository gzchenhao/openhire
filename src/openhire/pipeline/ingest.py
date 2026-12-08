"""The ingest pipeline — turns fetched ATS jobs into the durable index.

Per README §管线逻辑:
  1. ingest loop by freshness tier
  2. change detection via content_hash (unchanged → only refresh verified_at)
  3. LLM extraction ONLY on hash change (or new job)
  4. delist detection — vanished jobs get delisted_at set (row is never deleted)
  5. relist detection — a new job whose normalized title matches a delisted sibling
     inherits first_seen_at and increments relist_count
  6. ghost_score recomputed every crawl (it grows with staleness)
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass, field

from sqlalchemy import literal_column, select
from sqlalchemy.orm import Session

from .. import config
from ..ats import FetchResult, JobRecord, get_client
from ..db import Company, Job, session_scope
from .crawler import CompanyRef, fetch_all
from .extract import Extractor, HeuristicExtractor, get_extractor
from .ghost_score import compute_ghost_score
from . import text_rules
from .hashing import content_hash, normalize_title

SOURCE_ATS = "ats_public_api"  # protocol field ②


def source_for(company) -> str:
    """Protocol field ② for a row of this employer: what kind of system it was read from.
    An employer's self-reported roster is not a public ATS API and must not be labelled as
    one (ats/self_reported.py)."""
    from ..ats import self_reported

    if getattr(company, "ats_vendor", None) == self_reported.VENDOR:
        return self_reported.SOURCE
    return SOURCE_ATS


@dataclass
class IngestStats:
    companies_crawled: int = 0
    companies_failed: int = 0
    failed_tenants: list[str] = field(default_factory=list)
    # Boards whose list stopped part-way (FetchResult.complete is False): what was read is
    # stored, nothing is delisted on the strength of what was not (reports/166).
    companies_partial: int = 0
    partial_tenants: list[str] = field(default_factory=list)
    jobs_new: int = 0
    jobs_updated: int = 0
    jobs_unchanged: int = 0
    jobs_delisted: int = 0
    jobs_relisted: int = 0
    extractions: int = 0
    # Which rows this crawl delisted (id and title, first 50), so refresh_index can say WHICH
    # three went and not only that three did (persona test, 2026-10-29: the assistant could
    # not tell whether the delisted rows were the ones the user was watching).
    delisted_jobs: list[dict] = field(default_factory=list)
    # Rows whose employer-reported posting date moved on this crawl (old and new, first 50).
    # Moka's publishedAt for one 福瑞泰克 row went from 05-15 to 05-05 between two crawls and
    # refresh_index reported nothing (persona night 2026-11-07); the user saw two dates.
    posting_dates_changed: list[dict] = field(default_factory=list)
    # Which rows this crawl added (id and title, first 50): refresh_index named the delisted
    # rows but only counted the new ones (persona night 2026-11-09).
    new_jobs: list[dict] = field(default_factory=list)

    @property
    def jobs_seen(self) -> int:
        return self.jobs_new + self.jobs_updated + self.jobs_unchanged


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _job_pk(company_id: str, ats_job_id: str) -> str:
    return f"{company_id}:{ats_job_id}"


def _table_order(session: Session) -> tuple:
    """ORDER BY terms for "as the table holds the rows" (SQLite's rowid); none elsewhere."""
    return (literal_column("jobs.rowid"),) if session.get_bind().dialect.name == "sqlite" else ()


# --- Freshness tiers ----------------------------------------------------------
def is_company_hot(session: Session, company_id: str, now: dt.datetime) -> bool:
    """Hot = something changed in the last FRESHNESS_HOT_WINDOW_DAYS days."""
    window = now - dt.timedelta(days=config.FRESHNESS_HOT_WINDOW_DAYS)
    stmt = select(Job.id).where(
        Job.company_id == company_id,
        (Job.first_seen_at >= window) | (Job.delisted_at >= window),
    ).limit(1)
    return session.execute(stmt).first() is not None


def due_companies(session: Session, now: dt.datetime | None = None) -> list[Company]:
    """Companies whose last_crawled_at is older than their tier interval, honoring the
    30-minute per-tenant floor."""
    now = now or _now()
    floor = dt.timedelta(minutes=config.MIN_TENANT_INTERVAL_MINUTES)
    hot_iv = dt.timedelta(hours=config.FRESHNESS_HOT_INTERVAL_HOURS)
    cold_iv = dt.timedelta(hours=config.FRESHNESS_COLD_INTERVAL_HOURS)

    due: list[Company] = []
    for company in session.execute(select(Company).where(Company.retired_at.is_(None))).scalars():
        last = company.last_crawled_at
        if last is None:
            due.append(company)
            continue
        last = _aware(last)
        if now - last < floor:
            continue  # politeness: never within 30 min
        interval = hot_iv if is_company_hot(session, company.id, now) else cold_iv
        if now - last >= interval:
            due.append(company)
    return due


def _aware(d: dt.datetime) -> dt.datetime:
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


# --- Per-company ingest -------------------------------------------------------
def ingest_company(
    session: Session,
    company: Company,
    result: FetchResult,
    extractor: Extractor,
    stats: IngestStats,
    now: dt.datetime | None = None,
) -> None:
    now = now or _now()
    if not result.ok:
        stats.companies_failed += 1
        stats.failed_tenants.append(f"{company.ats_vendor}:{company.ats_tenant}")
        return

    stats.companies_crawled += 1
    # A zero-extraction sector never reaches a paid extractor, whatever this run was given
    # (Howard 2026-11-17: new sectors cost nothing; reports/150, 151).
    from ..seed.sectors import zero_extraction
    if zero_extraction(company.id) and not isinstance(extractor, HeuristicExtractor):
        extractor = HeuristicExtractor()

    # Load existing jobs for this company once.
    # In the order the table holds them: relist detection walks this dict and, between two
    # closed postings of one title taken down at the same moment, keeps the first it meets.
    # Found through the employer index (db/migrate.py) the rows would come back in another
    # order, so the order is asked for.
    existing: dict[str, Job] = {
        j.id: j
        for j in session.execute(
            select(Job).where(Job.company_id == company.id).order_by(*_table_order(session))
        ).scalars()
    }
    seen_ids: set[str] = set()
    # The first read of a board (a new employer, or one `ohp seed` has just pointed at the
    # board it moved to) cannot observe a re-post: every id on it is new to us, and a title
    # that matches a closed posting from the old board is, as far as we can tell, the same
    # posting carried over. Counting those as relists said that Shield AI had re-posted 499
    # of its 703 postings the day we switched to its new board (scratch run, reports/166).
    first_read_of_board = company.last_crawled_at is None

    for rec in result.records:
        pk = _job_pk(company.id, rec.ats_job_id)
        seen_ids.add(pk)
        chash = content_hash(rec.title, rec.description_raw)
        job = existing.get(pk)

        if job is None:
            _insert_new_job(session, company, rec, pk, chash, extractor, stats, now, existing,
                            detect_relist=not first_read_of_board,
                            relist_floor=_aware(company.board_since)
                            if company.board_since is not None else None)
        else:
            _update_job(job, rec, chash, extractor, stats, now)

    # Delist detection: previously-live jobs not seen this crawl. Only a whole list can say
    # a posting is gone. A list that stopped part-way (a rate limit after the first pages, a
    # cap the board sets) says nothing about the rows it did not reach: they keep their state
    # and their verified_at, and pass out of "live" by the 30-day rule if no later read
    # returns them (service.live_clause). Reading absence from a partial list as closure
    # marked about 2,100 of NVIDIA's postings closed in November 2026 (reports/166).
    if getattr(result, "complete", True):
        for pk, job in existing.items():
            if pk not in seen_ids and job.delisted_at is None:
                job.delisted_at = now
                stats.jobs_delisted += 1
                if len(stats.delisted_jobs) < 50:
                    stats.delisted_jobs.append({"job_id": pk, "title": job.title})
    else:
        stats.companies_partial += 1
        reason = getattr(result, "incomplete_reason", None)
        stats.partial_tenants.append(
            f"{company.ats_vendor}:{company.ats_tenant}" + (f" ({reason})" if reason else "")
        )

    # Recompute ghost_score for every live job (staleness grows over time), aged off the
    # real posting date when known.
    for job in existing.values():
        if job.delisted_at is None:
            anchor = _aware(job.posted_at) if job.posted_at else _aware(job.first_seen_at)
            job.ghost_score = compute_ghost_score(job.relist_count, anchor, now)

    company.last_crawled_at = now
    if company.name and result.records:
        pass  # name is authoritative from seed; ATS payloads vary


def _insert_new_job(
    session: Session,
    company: Company,
    rec: JobRecord,
    pk: str,
    chash: str,
    extractor: Extractor,
    stats: IngestStats,
    now: dt.datetime,
    existing: dict[str, Job],
    detect_relist: bool = True,
    relist_floor: dt.datetime | None = None,
) -> None:
    """Insert a brand-new job id, applying relist inheritance if applicable."""
    first_seen = now
    relist_count = 0

    # Relist detection: same company, same normalized title, an existing DELISTED sibling.
    # Off on the first read of a board (see ingest_company). After an employer moved
    # boards, postings the old board last returned (`relist_floor` = companies.board_since)
    # are never the sibling: they closed because we stopped reading that board, and the same
    # title turning up weeks later on the new one is a new opening, not a re-post.
    norm = normalize_title(rec.title) if detect_relist else None
    if norm:
        best = None
        for other in existing.values():
            if (relist_floor is not None and other.verified_at is not None
                    and _aware(other.verified_at) < relist_floor):
                continue
            if other.delisted_at is not None and normalize_title(other.title) == norm:
                if best is None or _aware(other.delisted_at) > _aware(best.delisted_at):
                    best = other
        if best is not None:
            relist_count = best.relist_count + 1
            first_seen = _aware(best.first_seen_at)
            stats.jobs_relisted += 1

    extraction = extractor.extract(rec)
    stats.extractions += 1

    # ghost_score ages off the real posting date when the ATS provides one.
    age_anchor = _aware(rec.posted_at) if rec.posted_at else first_seen
    job = Job(
        id=pk,
        company_id=company.id,
        title=rec.title,
        description_raw=rec.description_raw,
        skills=extraction.skills,
        remote_policy=extraction.remote_policy,
        salary_min=extraction.salary_min,
        salary_max=extraction.salary_max,
        salary_currency=extraction.salary_currency,
        salary_period=rec.salary_period,  # the ATS's own period (annual | monthly)
        salary_inferred=False,  # v0.1 never infers
        extraction_source=extraction.extractor,  # who actually answered, not who was asked
        location=rec.location,
        posted_at=_aware(rec.posted_at) if rec.posted_at else None,  # real ATS date
        updated_at=_aware(rec.updated_at) if rec.updated_at else None,
        first_seen_at=first_seen,
        verified_at=now,  # protocol field ①
        delisted_at=None,
        relist_count=relist_count,
        ghost_score=compute_ghost_score(relist_count, age_anchor, now),  # ③
        response_sla_days=None,  # ④ — always NULL in v0.1
        source=source_for(company),  # ②
        apply_channel=rec.apply_channel,  # ⑤
        content_hash=chash,
    )
    text_rules.stamp(job)  # after title and description are set
    session.add(job)
    existing[pk] = job
    stats.jobs_new += 1
    if len(stats.new_jobs) < 50:
        stats.new_jobs.append({"job_id": job.id, "title": job.title})


def _update_job(
    job: Job,
    rec: JobRecord,
    chash: str,
    extractor: Extractor,
    stats: IngestStats,
    now: dt.datetime,
) -> None:
    """Refresh an existing job. Re-extract only when the content hash changed."""
    job.verified_at = now  # protocol field ① — confirmed live again
    job.apply_channel = rec.apply_channel or job.apply_channel
    # Keep the real ATS posting dates fresh (posted_at is stable; updated_at moves).
    if rec.posted_at:
        new_posted = _aware(rec.posted_at)
        old_posted = _aware(job.posted_at) if job.posted_at else None
        if old_posted is not None and abs((new_posted - old_posted).total_seconds()) >= 86400:
            if len(stats.posting_dates_changed) < 50:
                stats.posting_dates_changed.append({
                    "job_id": job.id, "title": job.title,
                    "was": old_posted.date().isoformat(), "now": new_posted.date().isoformat(),
                })
        job.posted_at = new_posted
    if rec.updated_at:
        job.updated_at = _aware(rec.updated_at)

    # The ATS's own workplace field is authoritative and cheap to re-read: a reader fix (Greenhouse
    # "Remote-Friendly" locations, 0.8.59) must reach rows whose content did not change.
    if getattr(rec, "remote_hint", None) in ("remote", "hybrid", "onsite") and job.remote_policy != rec.remote_hint:
        job.remote_policy = rec.remote_hint

    if job.delisted_at is not None:
        # Same id reappeared at source → it is live again (not a relist).
        job.delisted_at = None

    if job.content_hash == chash:
        stats.jobs_unchanged += 1
        return

    if not (rec.description_raw or "").strip() and (job.description_raw or "").strip():
        # The source handed back the roster row but not the JD this time (a first-party
        # mirror's detail call can fail on one crawl and succeed on the next). The posting
        # is still live, so verified_at moved above; but replacing a real description and
        # the skills read from it with nothing would report a change the employer never
        # made. Keep what we have and leave content_hash alone, so the next crawl that
        # does carry the JD is compared against the real text, not against the gap.
        stats.jobs_unchanged += 1
        return

    # Content changed → re-extract.
    extraction = extractor.extract(rec)
    stats.extractions += 1
    job.title = rec.title
    job.description_raw = rec.description_raw
    job.skills = extraction.skills
    # The skills were just replaced by THIS extractor, so the provenance moves with them.
    # Leaving the old stamp is how a weekly heuristic re-crawl left "deepseek" on rows
    # whose skills it had overwritten, and also hid them from the monthly LLM pass, which
    # only re-extracts rows not already stamped as LLM.
    job.extraction_source = extraction.extractor
    job.remote_policy = extraction.remote_policy
    job.salary_min = extraction.salary_min
    job.salary_max = extraction.salary_max
    job.salary_currency = extraction.salary_currency
    job.salary_period = rec.salary_period
    job.location = rec.location
    job.content_hash = chash
    text_rules.stamp(job)  # the text changed, so its stored answers did too
    stats.jobs_updated += 1


# --- Orchestration ------------------------------------------------------------
def run_ingest(
    company_ids: list[str] | None = None,
    respect_interval: bool = True,
    on_progress=None,
) -> IngestStats:
    """Crawl due (or specified) companies and ingest. Synchronous entry point."""
    now = _now()
    with session_scope() as session:
        if company_ids:
            companies = list(
                session.execute(
                    select(Company).where(Company.id.in_(company_ids))
                ).scalars()
            )
        elif respect_interval:
            companies = due_companies(session, now)
        else:
            # "Every company" means every company this index still reads. An employer the
            # seed list dropped (companies.retired_at) keeps its rows, and its board is not
            # asked again: Citi, Barclays and Fidelity International were moved out of the
            # seed list on 2026-11-30 because Workday refused the weekly read, and the weekly
            # run went on asking them, and counting the refusals, until 0.9.6 (reports/166).
            # Naming a company (company_ids) still reads it.
            companies = list(
                session.execute(select(Company).where(Company.retired_at.is_(None))).scalars()
            )

        refs = [
            CompanyRef(c.id, c.ats_vendor, c.ats_tenant, c.name) for c in companies
        ]
        by_id = {c.id: c for c in companies}

    stats = IngestStats()
    if not refs:
        return stats

    def _on_fetch(company_ref, result):
        if on_progress:
            on_progress("fetch", company_ref, result)

    results = asyncio.run(fetch_all(refs, on_result=_on_fetch))

    extractor = get_extractor()
    # Write phase — one session; ingest each company transactionally-ish.
    with session_scope() as session:
        for cid, result in results.items():
            company = session.get(Company, cid)
            if company is None:
                continue
            ingest_company(session, company, result, extractor, stats, now)
            if on_progress:
                on_progress("ingest", by_id.get(cid), result)

    return stats
