"""Seed the `companies` table by verifying candidate tenants live.

Per README §数据源: a tenant slug MUST be validated at runtime — only tenants that
currently return HTTP 200 with a jobs array are inserted (`verified` stays False; that
column is reserved for v0.3 employer claim, distinct from tenant validity).
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass

from sqlalchemy import select

from ..ats import base_tenant, get_client
from ..db import Company, session_scope
from ..seed import all_candidates
from .crawler import CompanyRef, fetch_all


@dataclass
class SeedStats:
    verified: int = 0
    rejected: int = 0
    not_read: int = 0   # already here on the same board: left to the crawl (0.9.10)
    total_jobs: int = 0
    inserted: int = 0
    rejected_tenants: list[str] = None  # type: ignore
    # What retire_dropped did this run: {"retired": [...], "removed": [...], "closed": [...],
    # "returned": [...]}.
    retirement: dict = None  # type: ignore

    def __post_init__(self):
        if self.rejected_tenants is None:
            self.rejected_tenants = []
        if self.retirement is None:
            self.retirement = {}


def seed_companies(on_result=None, revalidate: bool = False) -> SeedStats:
    """Bring the companies table in line with the seed roster.

    A candidate new to this index, or one whose row points at another board than the roster
    now names, is read once and registered only if the board answers. A candidate already
    here on the same board is not read (0.9.10): until then every run read all of them, the
    crawl that followed read all of them again, and a board was asked for its whole list
    twice a week to learn what the second read alone would have shown. A board that has
    stopped answering shows up in the crawl's failures, where its rows are left as they are.
    `revalidate` reads every candidate, as before."""
    candidates = all_candidates()
    by_slug = {c.slug: c for c in candidates}
    with session_scope() as session:
        boards = {cid: (vendor, tenant) for cid, vendor, tenant in session.execute(
            select(Company.id, Company.ats_vendor, Company.ats_tenant))}
    to_read = [c for c in candidates if revalidate or boards.get(c.slug) != (c.vendor, c.tenant)]
    # Reuse the crawler's concurrency + politeness by treating candidates as refs.
    # `id` is OUR slug and `ats_tenant` is the board to fetch — identical for most
    # companies, deliberately different for one that migrated ATS (see Candidate.slug).
    refs = [
        CompanyRef(id=c.slug, ats_vendor=c.vendor, ats_tenant=c.tenant, name=c.name)
        for c in to_read
    ]

    results = asyncio.run(fetch_all(refs, on_result=on_result, probe=True)) if refs else {}

    stats = SeedStats()
    now = dt.datetime.now(dt.timezone.utc)
    with session_scope() as session:
        for cand in candidates:
            if cand.slug in results:
                continue
            # Here already, on the board the roster names: nothing to ask the board. The
            # name and the careers page come from the roster, so a correction to either
            # still lands.
            company = session.get(Company, cand.slug)
            if company is None:      # removed between the two sessions; the next run reads it
                continue
            stats.not_read += 1
            company.name = cand.name
            company.careers_url = get_client(cand.vendor).careers_url(base_tenant(cand.tenant))
        for slug, result in results.items():
            cand = by_slug[slug]
            if not (result.ok and result.count > 0):
                stats.rejected += 1
                stats.rejected_tenants.append(f"{cand.vendor}:{slug}")
                continue

            stats.verified += 1
            stats.total_jobs += result.count
            client = get_client(cand.vendor)
            company = session.get(Company, slug)
            if company is None:
                company = Company(
                    id=slug,
                    name=cand.name,
                    ats_vendor=cand.vendor,
                    ats_tenant=cand.tenant,
                    careers_url=client.careers_url(base_tenant(cand.tenant)),
                    verified=False,
                )
                session.add(company)
                stats.inserted += 1
            else:
                # Re-point an existing employer at its current board without touching
                # `companies.id`, so the job history stays attached to the same row.
                if (company.ats_vendor, company.ats_tenant) != (cand.vendor, cand.tenant):
                    # A board this index has never read: ingest takes last_crawled_at IS NULL
                    # as "first read", when a new id cannot be counted as a re-post. And
                    # `board_since` stays as the line between the two boards for every later
                    # read: a posting that closed with the old board is not a closed posting
                    # the employer then put up again.
                    company.last_crawled_at = None
                    company.board_since = now
                company.name = cand.name
                company.ats_vendor = cand.vendor
                company.ats_tenant = cand.tenant
                company.careers_url = client.careers_url(base_tenant(cand.tenant))

        apply_claims(session)
        stats.retirement = retire_dropped(session, now)
    return stats


def retire_dropped(session, now: dt.datetime | None = None) -> dict[str, list[str]]:
    """Make `companies` agree with the seed list about which boards this index still reads.

    The seed list is where an employer enters the public index, and until 0.9.6 nothing took
    one out: a row dropped from the list stayed in `companies`, travelled in every snapshot,
    and was asked for its postings every week. Citi, Barclays and Fidelity International were
    moved to the portal directory on 2026-11-30 with the words "we stop rather than work
    around it", and the weekly run went on asking their boards, and counting each refusal
    against the run, until one extra refusal failed the whole refresh (reports/166).

    For every company the seed list no longer carries (never one the user added):
      * no posting was ever stored: the row is removed, so a lookup reaches the portal
        directory's account of the employer and not an "indexed, 0 postings" one;
      * postings are stored: the row stays as history with `retired_at` set, which is what
        `ohp ingest` reads to leave the board alone;
      * the board itself is gone (seed.candidates.BOARDS_GONE): its live postings are
        closed. Their addresses stopped existing, which is what `delisted_at` records.
        An employer we merely stopped reading keeps its postings as they are: they pass out
        of "live" by the 30-day rule, because we do not know that they closed.
    A company that is back in the seed list has `retired_at` cleared. Idempotent.
    """
    from ..db import Job
    from ..seed.candidates import BOARDS_GONE

    now = now or dt.datetime.now(dt.timezone.utc)
    seeded = {c.slug for c in all_candidates()}
    out: dict[str, list[str]] = {"retired": [], "removed": [], "closed": [], "returned": []}
    for company in list(session.execute(select(Company)).scalars()):
        if getattr(company, "user_added", False):
            continue
        if company.id in seeded:
            if company.retired_at is not None:
                company.retired_at = None
                out["returned"].append(company.id)
            continue
        has_postings = session.execute(
            select(Job.id).where(Job.company_id == company.id).limit(1)
        ).first() is not None
        if not has_postings:
            session.delete(company)
            out["removed"].append(company.id)
            continue
        if company.retired_at is None:
            company.retired_at = now
            out["retired"].append(company.id)
        if company.id in BOARDS_GONE:
            closed = 0
            for job in session.execute(
                select(Job).where(Job.company_id == company.id, Job.delisted_at.is_(None))
            ).scalars():
                job.delisted_at = now
                closed += 1
            if closed:
                out["closed"].append(f"{company.id} ({closed})")
    return out


def apply_claims(session) -> int:
    """Make the DB match `seed/claims.py`. Declarative: an entry deleted there is withdrawn
    here. Runs inside `ohp seed`, which CI runs weekly, so a claim survives every rebuild
    without anyone remembering to re-apply it.

    Never touches ranking. A claim sets `verified`, the employer's declared reply window,
    and the date — nothing that could move a posting up a page.
    """
    from ..seed.claims import CLAIMS

    claimed = {c.company_id: c for c in CLAIMS}
    applied = 0
    for company in session.execute(select(Company)).scalars():
        claim = claimed.get(company.id)
        if claim is None:
            if company.verified or company.response_sla_days is not None or company.claimed_at:
                company.verified = False
                company.response_sla_days = None
                company.claimed_at = None
            continue
        company.verified = True
        company.response_sla_days = claim.response_sla_days
        company.claimed_at = dt.datetime.combine(
            claim.claimed_on, dt.time.min, tzinfo=dt.timezone.utc
        )
        applied += 1
    return applied


def stale_claim_titles(session) -> dict[str, list[str]]:
    """Declared titles that no longer match any live posting, per company.

    A correction is matched by title, so it goes quiet the moment an employer renames or
    closes that role — and it goes quiet in exactly the way nobody notices: no error, just
    an employer who thinks we are still saying what they asked us to say. CI runs this
    weekly and prints the misses so a dead declaration surfaces instead of rotting.
    """
    from ..db import Job
    from ..seed.claims import CLAIMS, _norm

    out: dict[str, list[str]] = {}
    for claim in CLAIMS:
        declared = [
            *claim.evergreen_titles, *claim.hard_to_fill_titles, *claim.closed_titles,
            *claim.notes_by_title.keys(),
        ]
        if not declared:
            continue
        live = {
            _norm(t) for t in session.execute(
                select(Job.title).where(
                    Job.company_id == claim.company_id, Job.delisted_at.is_(None)
                )
            ).scalars()
        }
        missing = [t for t in declared if _norm(t) not in live]
        if missing:
            out[claim.company_id] = missing
    return out
