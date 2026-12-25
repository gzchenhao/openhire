"""SQLAlchemy models — a 1:1 mirror of schema.sql.

Table/column names match the canonical Postgres DDL exactly; the privacy tests
introspect these classes to prove `watches` and `applications` carry no PII.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Integer,
    Text,
    event,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .types import JSONDict, StringArray, TZDateTime


class Base(DeclarativeBase):
    pass


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # slug
    name: Mapped[str] = mapped_column(Text, nullable=False)
    ats_vendor: Mapped[str] = mapped_column(Text, nullable=False)  # greenhouse|lever|ashby
    ats_tenant: Mapped[str] = mapped_column(Text, nullable=False)
    careers_url: Mapped[str | None] = mapped_column(Text)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)  # set by an employer claim
    last_crawled_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    # Protocol field ④, employer-declared. NEVER inferred, estimated, or bought: we cannot
    # observe a reply (the application goes straight to the employer and never touches us),
    # so the only honest source is the employer saying it themselves when they claim.
    response_sla_days: Mapped[int | None] = mapped_column(Integer)
    claimed_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    # An employer this user added to their own index (add_employer, 0.8.13). Such rows and
    # their postings never go into a published snapshot and survive every refresh; they
    # say where one person is looking, which makes them that person's data.
    user_added: Mapped[bool] = mapped_column(Boolean, default=False)
    # When the public index stopped reading this employer's board (the seed list dropped it:
    # the board is gone, or the employer's system refuses our weekly read). The row and its
    # postings stay as history; `ohp ingest` no longer asks the board. NULL = still read.
    # Set and cleared by `ohp seed` (pipeline/seed_runner.retire_dropped), 0.9.6.
    retired_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    # When `ohp seed` pointed this employer at the board it reads now (it moved from one
    # system to another). Postings last returned before this moment came from the old board;
    # relist detection never matches a new id against them, because the board they closed
    # on is not the board being read. NULL = the employer never moved. 0.9.6.
    board_since: Mapped[dt.datetime | None] = mapped_column(TZDateTime)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # {company_id}:{ats_job_id}
    company_id: Mapped[str] = mapped_column(Text, ForeignKey("companies.id"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description_raw: Mapped[str | None] = mapped_column(Text)
    skills: Mapped[list[str]] = mapped_column(StringArray, default=list)
    # Coarse job family (sales|engineering|data|product|design|marketing|ops|other) — the
    # filter that keeps sales / solutions-architect roles out of engineering searches.
    # Filled by `ohp extract-role-family` (GLM or DeepSeek) and carried in the published
    # snapshot: ~99% of live rows have it, so the filter is effective, not a no-op.
    role_family: Mapped[str | None] = mapped_column(Text)
    remote_policy: Mapped[str | None] = mapped_column(Text)  # remote|hybrid|onsite|unknown
    salary_min: Mapped[int | None] = mapped_column(Integer)
    salary_max: Mapped[int | None] = mapped_column(Integer)
    salary_currency: Mapped[str | None] = mapped_column(Text)
    # annual | monthly — the period the employer PUBLISHED the figure in. Chinese ATSes
    # quote 月薪 ("25K-50K 元/月"); storing that as-is next to annual USD would make a
    # 25,000 CNY/month role look like a low-paid one. The stored numbers are never
    # rewritten — only comparisons annualise (see service._annualised).
    salary_period: Mapped[str | None] = mapped_column(Text, default="annual")
    salary_inferred: Mapped[bool] = mapped_column(Boolean, default=False)
    location: Mapped[str | None] = mapped_column(Text)
    # Real ATS-provided posting dates — the employer's own truth, distinct from when WE
    # first crawled it (first_seen_at). datePosted and ghost_score age are anchored here;
    # null only when the ATS exposes no date (then we fall back to first_seen_at).
    posted_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    updated_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    first_seen_at: Mapped[dt.datetime] = mapped_column(TZDateTime, nullable=False)
    # 协议字段①: last time we confirmed this posting live at the source.
    verified_at: Mapped[dt.datetime] = mapped_column(TZDateTime, nullable=False)
    delisted_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    relist_count: Mapped[int] = mapped_column(Integer, default=0)
    ghost_score: Mapped[float] = mapped_column(Float, default=0.0)  # 协议字段③
    # 协议字段④: v0.1 always NULL (only meaningful after employer claim).
    response_sla_days: Mapped[int | None] = mapped_column(Integer)
    # 协议字段②: employer_site | ats_public_api
    source: Mapped[str] = mapped_column(Text, nullable=False)
    # 协议字段⑤: always the employer's own apply URL.
    apply_channel: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)

    # --- Extraction provenance + rollback (v0.1 quality work) ---
    # Which extractor produced the current skills/remote/salary values.
    extraction_source: Mapped[str] = mapped_column(Text, default="heuristic")
    # The prior heuristic values, preserved so an LLM rebuild can be compared / rolled back.
    skills_fallback: Mapped[list[str]] = mapped_column(StringArray, default=list)
    remote_policy_fallback: Mapped[str | None] = mapped_column(Text)
    salary_min_fallback: Mapped[int | None] = mapped_column(Integer)
    salary_max_fallback: Mapped[int | None] = mapped_column(Integer)
    salary_currency_fallback: Mapped[str | None] = mapped_column(Text)

    # --- What a scan needs from the text, read once (0.9.4; pipeline.text_rules) ---
    # The level, the years asked for, the hiring track and whether a new graduate is in scope,
    # as JSON text, and the version of the rules that wrote it. A stored answer is used only
    # when the version is today's; anything else is read from the text at query time.
    text_rules_v: Mapped[str | None] = mapped_column(Text)
    text_rules: Mapped[str | None] = mapped_column(Text)


class Watch(Base):
    __tablename__ = "watches"
    # NO PII COLUMNS. EVER. (enforced by tests/test_privacy.py)

    watch_id: Mapped[str] = mapped_column(Text, primary_key=True)  # w_xxxx
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)  # anonymous, e.g. #a3f9
    filters: Mapped[dict] = mapped_column(JSONDict, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        TZDateTime, default=_utcnow, server_default=func.now()
    )
    last_notified_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Application(Base):
    __tablename__ = "applications"
    # NO PII COLUMNS. EVER. (enforced by tests/test_privacy.py)

    receipt_id: Mapped[str] = mapped_column(Text, primary_key=True)  # r_xxxx
    job_id: Mapped[str] = mapped_column(Text, ForeignKey("jobs.id"))
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    authorized: Mapped[bool] = mapped_column(Boolean, nullable=False)
    delivered_via: Mapped[str] = mapped_column(Text, nullable=False)  # v0.1 always employer_site
    created_at: Mapped[dt.datetime] = mapped_column(
        TZDateTime, default=_utcnow, server_default=func.now()
    )
    # 0.9.17: the user took back an authorization recorded by mistake. The row stays as the
    # trace, with authorized set to FALSE, so any count of authorized rows is right by itself.
    withdrawn_at: Mapped[dt.datetime | None] = mapped_column(TZDateTime)


def _text_changed(target: Job, value, oldvalue, initiator) -> None:
    """The stored text rules were read from the old title and description: a new value for
    either makes them nobody's answer. Clearing the version is all it takes (a scan then
    reads the text itself); whoever wrote the text stamps the row again when it can
    (pipeline.text_rules.stamp, called AFTER the fields are set)."""
    if value != oldvalue:   # an unloaded old value compares unequal: cleared, the safe side
        target.text_rules_v = None


event.listen(Job.title, "set", _text_changed)
event.listen(Job.description_raw, "set", _text_changed)
