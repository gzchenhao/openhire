"""Tiny forward-only migrations (add-column-if-missing).

SQLAlchemy's create_all never ALTERs existing tables, so when we add columns to a model
we add them to a live DB here. Idempotent and dialect-aware (SQLite / Postgres).
"""

from __future__ import annotations

from sqlalchemy import inspect, text

from .session import get_engine, init_db

# name -> (sqlite_type, postgres_type)
_EXTRACTION_COLUMNS = {
    "extraction_source": ("TEXT", "TEXT"),
    "skills_fallback": ("TEXT", "TEXT[]"),
    "remote_policy_fallback": ("TEXT", "TEXT"),
    "salary_min_fallback": ("INTEGER", "INT"),
    "salary_max_fallback": ("INTEGER", "INT"),
    "salary_currency_fallback": ("TEXT", "TEXT"),
    # Real ATS posting dates (P0-2): datePosted / ghost_score age anchor on these.
    "posted_at": ("TIMESTAMP", "TIMESTAMPTZ"),
    "updated_at": ("TIMESTAMP", "TIMESTAMPTZ"),
    # Coarse job family — column frozen now; population pending a DeepSeek pass.
    "role_family": ("TEXT", "TEXT"),
    # annual | monthly — the period the employer published the pay in (v0.2).
    "salary_period": ("TEXT", "TEXT"),
    # 0.9.4: what a scan needs from the text, read once (pipeline.text_rules). NULL on every
    # row of an index built before it: those rows are read from their text at query time.
    "text_rules_v": ("TEXT", "TEXT"),
    "text_rules": ("TEXT", "TEXT"),
}

# Employer-declared, never inferred. Protocol field ④ is the employer's own commitment, so
# it lives on the company and is applied to their postings at read time — that way it
# survives every re-crawl and automatically covers roles they post later.
_COMPANY_COLUMNS = {
    "response_sla_days": ("INTEGER", "INT"),
    "claimed_at": ("TIMESTAMP", "TIMESTAMPTZ"),
    # 0.8.13: employers the user added themselves (never published, always carried over).
    "user_added": ("BOOLEAN DEFAULT 0", "BOOLEAN DEFAULT FALSE"),
    # 0.9.6: when the public index stopped reading this employer (seed_runner.retire_dropped).
    "retired_at": ("TIMESTAMP", "TIMESTAMPTZ"),
    # 0.9.6: when `ohp seed` pointed this employer at the board it moved to.
    "board_since": ("TIMESTAMP", "TIMESTAMPTZ"),
}

# 0.9.17: when the user took back an authorization recorded by mistake.
_APPLICATION_COLUMNS = {
    "withdrawn_at": ("TIMESTAMP", "TIMESTAMPTZ"),
}


# 0.9.8: the two indexes every read goes through. The `jobs` table had none but its primary
# key, and the description is the fourth column of each row, so SQLite had to walk every row's
# text to reach the columns behind it: measured on the 2026-12-08 public index (379 MB, 55,006
# rows), one search read the file three times over (766 MB), a company lookup nine times, one
# posting card fourteen times. The hosted instance has 512 MB and a tenth of a core, and
# answered a plain search in 12 to 14 seconds (reports/165).
#
#   ix_jobs_live_scan   the live postings only (not delisted), with every column a scan
#                       filters or scores on. A search reads this index (11 MB) and never the
#                       table; `max(verified_at)` of the live set is its last entry.
#   ix_jobs_company     every posting, by employer: the counts and medians of one employer
#                       (get_company_info, check_posting, the weekly read) are a range of it.
#
# Built on the machine that opens the index, never shipped: the public snapshot copies tables
# only (pipeline.snapshot), so its size does not change and a client older than these indexes
# plans its queries exactly as before. Building both takes well under a second on a laptop.
# SQLite only: a b-tree entry of this width is over Postgres's limit.
_LIVE_SCAN_COLUMNS = (
    "verified_at", "company_id", "id", "title", "location", "remote_policy", "role_family",
    "posted_at", "first_seen_at", "salary_min", "salary_max", "salary_currency", "salary_period",
    "skills", "text_rules_v", "text_rules", "delisted_at",
)
_COMPANY_COLUMNS_INDEXED = (
    "company_id", "delisted_at", "verified_at", "posted_at", "first_seen_at", "updated_at",
    "relist_count", "ghost_score", "title", "location", "id",
)
SCAN_INDEXES = {
    "ix_jobs_live_scan": (
        f"CREATE INDEX ix_jobs_live_scan ON jobs ({', '.join(_LIVE_SCAN_COLUMNS)}) "
        "WHERE delisted_at IS NULL"
    ),
    "ix_jobs_company": f"CREATE INDEX ix_jobs_company ON jobs ({', '.join(_COMPANY_COLUMNS_INDEXED)})",
}


def ensure_indexes(engine=None) -> list[str]:
    """Build the scan indexes this build expects where they are missing or were built by another
    build with other columns. Returns the names (re)built. Never raises on a database it cannot
    write right now (another process holds it, or the file is read-only): an index is speed,
    not correctness, and the next open tries again."""
    from sqlalchemy.exc import DBAPIError

    engine = engine or get_engine()
    if engine.dialect.name != "sqlite":
        return []
    built: list[str] = []
    try:
        with engine.begin() as conn:
            have = dict(conn.execute(text(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'jobs'")).all())
            for name, ddl in SCAN_INDEXES.items():
                if " ".join((have.get(name) or "").split()) == ddl:
                    continue
                if name in have:
                    conn.execute(text(f"DROP INDEX {name}"))
                conn.execute(text(ddl))
                built.append(name)
    except DBAPIError:
        return []
    return built


def ensure_schema() -> list[str]:
    """Create tables if absent, then add any missing columns. Returns columns added."""
    init_db()
    return add_missing_columns()


def add_missing_columns() -> list[str]:
    """The ALTERs alone, without create_all. Called from init_db(), so EVERY entry point
    that opens a database gets them — that is the point.

    2026-09-14/15: v0.6.0 shipped to PyPI with two new `companies` columns while the
    published snapshot still predated them. Since a new user bootstraps from that
    snapshot, `uvx openhire@latest serve` then crashed on the first search with
    `no such column: companies.response_sla_days`, and the weekly refresh workflow died
    the same way. The release rule we had ("publish to PyPI before refreshing the
    snapshot") only guards old client + new data; this is new client + old data, the
    same fault through the other door. Migrating on open closes both.
    """
    engine = get_engine()
    dialect = engine.dialect.name
    added: list[str] = []

    existing = {c["name"] for c in inspect(engine).get_columns("jobs")}
    with engine.begin() as conn:
        for name, (sqlite_t, pg_t) in _EXTRACTION_COLUMNS.items():
            if name in existing:
                continue
            col_type = pg_t if dialect == "postgresql" else sqlite_t
            conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {name} {col_type}"))
            added.append(name)
        if "extraction_source" in added:
            conn.execute(
                text("UPDATE jobs SET extraction_source = 'heuristic' "
                     "WHERE extraction_source IS NULL")
            )
        if "salary_period" in added:
            # Every pre-v0.2 row came from a Western ATS quoting annual pay; the Chinese
            # portals (Beisen) quote 月薪, so those are corrected to monthly.
            conn.execute(
                text("UPDATE jobs SET salary_period = 'annual' WHERE salary_period IS NULL")
            )
            conn.execute(
                text(
                    "UPDATE jobs SET salary_period = 'monthly' WHERE company_id IN "
                    "(SELECT id FROM companies WHERE ats_vendor = 'beisen')"
                )
            )

    for table, columns in (("companies", _COMPANY_COLUMNS), ("applications", _APPLICATION_COLUMNS)):
        have = {c["name"] for c in inspect(engine).get_columns(table)}
        with engine.begin() as conn:
            for name, (sqlite_t, pg_t) in columns.items():
                if name in have:
                    continue
                col_type = pg_t if dialect == "postgresql" else sqlite_t
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}"))
                added.append(f"{table}.{name}")
    return added
