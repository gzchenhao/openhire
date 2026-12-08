"""Every read goes through an index, and answers what it answered before (0.9.8).

The `jobs` table had no index but its primary key, and the description is the fourth column of
a row, so SQLite walked every row's text to reach the columns behind it. Measured on the public
index of 2026-12-08 (379 MB, 55,006 rows): one plain search read the file three times over
(766 MB), a company lookup nine times, one posting card fourteen times; a session of 112 tool
calls read 194,243 MB. The hosted instance has 512 MB of memory and a tenth of a core and took
12 to 14 seconds for a plain search (reports/165). With the two indexes of db/migrate.py the
same 112 calls read 2,018 MB and returned the same answers, field for field (reports/169).

What is pinned here: opening a database builds the indexes; no read scans the table; a search
reads the index of the live postings and, when no filter decides on the text, nothing else;
equal scores still fall in the order the table holds the rows in; an index never changes an
answer; the public snapshot carries tables only, in table order.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import sqlite3

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from openhire import cards, dashboard, service
from openhire.db import migrate
from openhire.db.models import Base, Company, Job
from openhire.pipeline import text_rules

NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
FP = "#a1b2c3-d4e5f6-a7b8c9-d0e1f2"
ROWS = 600


def _job(i: int) -> Job:
    company = ("acme", "beta", "gamma")[i % 3]
    # Postings come in groups of six with one posting date, so six rows tie on every score;
    # and the later a row was written the EARLIER it was last verified, so the order of the
    # live-scan index (verified_at first) is the reverse of the order of the table.
    posted = NOW - dt.timedelta(days=(i // 6) % 80)
    senior = i % 4 == 0
    title = ("Senior Perception Engineer" if senior else "Perception Engineer") if i % 5 else "Recruiter"
    body = f"row {i}. " + ("We need 5+ years of experience. " if senior else "New graduates welcome. ") + "x" * 4000
    return Job(
        id=f"{company}:{i}", company_id=company, title=title, description_raw=body,
        skills=["python", "pytorch"] if i % 2 else ["c++"], remote_policy="remote" if i % 7 == 0 else "onsite",
        location=("上海", "Mountain View, CA", "Remote - US")[i % 3], first_seen_at=posted, posted_at=posted,
        verified_at=NOW - dt.timedelta(minutes=i), delisted_at=NOW - dt.timedelta(days=3) if i % 10 == 9 else None,
        source="ats_public_api", content_hash=f"h{i}", ghost_score=0.1, relist_count=i % 2,
        salary_min=150_000 if i % 3 == 1 else None, salary_max=200_000 if i % 3 == 1 else None,
        salary_currency="USD" if i % 3 == 1 else None, salary_period="annual", role_family="engineering" if i % 5 else None,
        apply_channel=f"https://job-boards.greenhouse.io/{company}/jobs/{i}",
    )


def _build(path, indexed: bool):
    eng = create_engine(f"sqlite+pysqlite:///{path}", future=True)
    Base.metadata.create_all(eng)
    with Session(eng, future=True) as s:
        for cid in ("acme", "beta", "gamma"):
            s.add(Company(id=cid, name=cid.title(), ats_vendor="greenhouse", ats_tenant=cid, last_crawled_at=NOW))
        s.add_all([_job(i) for i in range(ROWS)])
        s.commit()
        # Half the rows carry today's stored text rules; the other half are read from the text.
        for job in s.query(Job).filter(Job.id.like("%0")).all() + s.query(Job).filter(Job.id.like("%5")).all():
            job.text_rules = text_rules.encode(text_rules.compute(job.title, job.description_raw),
                                               job.title, job.description_raw)
            job.text_rules_v = text_rules.RULES_VERSION
        s.commit()
    if indexed:
        assert sorted(migrate.ensure_indexes(eng)) == sorted(migrate.SCAN_INDEXES)
    return eng


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    eng = _build(tmp_path_factory.mktemp("ix") / "index.db", indexed=True)
    yield eng
    eng.dispose()


@pytest.fixture(scope="module")
def bare_engine(tmp_path_factory):
    """The same rows with no index at all: the index as every release before 0.9.8 read it."""
    eng = _build(tmp_path_factory.mktemp("bare") / "index.db", indexed=False)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    with Session(engine, future=True) as s:
        yield s


def _plans(engine, run) -> list[tuple[str, str]]:
    """(statement, plan) of every read of `jobs` that `run` makes, as SQLite plans it."""
    seen: list[tuple[str, tuple]] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if "FROM jobs" in statement and statement.lstrip().upper().startswith("SELECT"):
            seen.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", record)
    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    out = []
    with engine.connect() as conn:
        for statement, parameters in seen:
            plan = " | ".join(r[3] for r in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters))
            out.append((statement, plan))
    return out


# --- the indexes are there ------------------------------------------------------------------
def test_opening_a_database_builds_both_indexes():
    from openhire.db.session import get_engine, init_db

    init_db()
    with get_engine().connect() as conn:
        have = dict(conn.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'index'")).all())
    for name, ddl in migrate.SCAN_INDEXES.items():
        assert " ".join(have[name].split()) == ddl
    assert migrate.ensure_indexes() == []          # and a second open builds nothing


def test_the_indexes_name_columns_the_table_has():
    columns = set(Job.__table__.c.keys())
    assert set(migrate._LIVE_SCAN_COLUMNS) <= columns and set(migrate._COMPANY_COLUMNS_INDEXED) <= columns
    # The text is what the indexes exist to stay away from.
    assert "description_raw" not in migrate._LIVE_SCAN_COLUMNS + migrate._COMPANY_COLUMNS_INDEXED
    # A partial index answers a query only when the query says the same thing (service.live_clause).
    assert migrate.SCAN_INDEXES["ix_jobs_live_scan"].endswith("WHERE delisted_at IS NULL")


def test_an_index_another_build_defined_is_rebuilt(tmp_path):
    eng = _build(tmp_path / "old.db", indexed=True)
    try:
        with eng.begin() as conn:
            conn.execute(text("DROP INDEX ix_jobs_company"))
            conn.execute(text("CREATE INDEX ix_jobs_company ON jobs (company_id)"))
        assert migrate.ensure_indexes(eng) == ["ix_jobs_company"]
        assert migrate.ensure_indexes(eng) == []
        with eng.connect() as conn:
            now = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'ix_jobs_company'")).scalar()
        assert " ".join(now.split()) == migrate.SCAN_INDEXES["ix_jobs_company"]
    finally:
        eng.dispose()


# --- no read scans the table ------------------------------------------------------------------
def _every_tool(session) -> dict:
    """One call of everything that reads postings, as the tools call it."""
    out: dict = {}
    searches = [
        {}, dict(skills=["python"]), dict(required_skills=["python", "pytorch"]), dict(title=["perception"]),
        dict(seniority=["senior"]), dict(entry_level=True), dict(company="acme"), dict(sector="embodied_ai"),
        dict(location="上海"), dict(remote=True), dict(remote_scope="country_locked"), dict(role_family="hr"),
        dict(min_salary=100_000, currency="USD", require_stated_salary=True), dict(posted_within_days=14),
        dict(title_exclude=["senior"], limit=50, offset=20), dict(skills=["no-such-skill"]), dict(location="Mars"),
        dict(collapse_role_group=True, limit=100),
    ]
    for kw in searches:
        total: dict = {}
        rows = service.search_jobs(session, now=NOW, total_out=total, **kw)
        out[f"search {json.dumps(kw, ensure_ascii=False, sort_keys=True)}"] = (rows, total)
        if not rows:
            known = {k: kw.get(k) for k in ("skills", "required_skills", "location", "company")}
            out[f"empty {json.dumps(kw, ensure_ascii=False, sort_keys=True)}"] = service.diagnose_empty_search(
                session, now=NOW, **known)
    out["skills"] = service.skill_diagnostics(session, ["python", "kubernets"], None)
    out["employers"] = service.live_employer_count(session)
    out["company"] = [service.get_company_info(session, c, now=NOW) for c in ("acme", "beta")]
    out["cards"] = [cards.check_posting(session, j, now=NOW) for j in ("acme:0", "beta:1", "gamma:599", "acme:9")]
    out["job"] = service.get_job(session, "beta:4", now=NOW)
    out["pay"] = [service.salary_benchmark(session, "USD"),
                  service.salary_benchmark(session, "USD", seniority=["senior"], years_min=3)]
    for filters in (dict(skills=["python"], location="上海"), dict(entry_level=True), dict(company="beta", seniority=["senior"])):
        w = service.watch_intent(session, FP, filters, now=NOW)
        w.pop("watch_id", None)
        for other in w.get("existing_watch_list") or []:
            other.pop("watch_id", None)
        out[f"watch {json.dumps(filters, ensure_ascii=False, sort_keys=True)}"] = w
    pulled = service.check_watches(session, FP, now=NOW)
    for r in pulled["results"]:
        r.pop("watch_id", None)
    out["pull"] = pulled
    out["applications"] = service.check_applications(session, FP, add_job_ids=["acme:0", "beta:19", "gamma:2"], now=NOW)
    board = dashboard.build(session, FP, now=NOW)
    for w in board["watches"]:
        w.pop("watch_id", None)
    out["dashboard"] = board
    return out


def test_no_read_scans_the_table(db, engine):
    plans = _plans(engine, lambda: _every_tool(db))
    db.rollback()
    assert len(plans) > 80
    scans = [(s, p) for s, p in plans if any(step == "SCAN jobs" for step in p.split(" | "))]
    assert not scans, "a read walked the whole table, text and all:\n" + "\n".join(f"{p}\n   {s[:200]}" for s, p in scans[:5])
    # And every read was answered from one of the two indexes or by primary key.
    for s, p in plans:
        assert "ix_jobs_live_scan" in p or "ix_jobs_company" in p or "sqlite_autoindex_jobs_1" in p, (p, s[:200])


def _scan_plans(db, engine, **filters) -> list[str]:
    first = [filters.pop(k, None) for k in ("skills", "remote", "min_salary")]
    got = _plans(engine, lambda: service._count_matches(db, *first, None, NOW, **filters))
    return [p for s, p in got if "jobs.rowid AS seq" in s]


def test_a_search_reads_the_index_of_the_live_postings_and_not_the_table(db, engine):
    from openhire.seed.sectors import company_ids_in

    assert company_ids_in("embodied_ai")
    for filters in ({}, dict(title=["perception"]), dict(company_ids=["acme"]), dict(company_ids=["acme", "beta"]),
                    dict(sector="embodied_ai"), dict(location="上海"), dict(remote=True), dict(role_family="hr"),
                    dict(min_salary=100_000, currency="USD", require_stated_salary=True),
                    dict(posted_within_days=14), dict(title_exclude=["senior"])):
        plans = _scan_plans(db, engine, **filters)
        assert plans and all("COVERING INDEX ix_jobs_live_scan" in p for p in plans), (filters, plans)
    with_skills = _scan_plans(db, engine, skills=["python"], required_skills=["pytorch"])
    assert with_skills and all("COVERING INDEX ix_jobs_live_scan" in p for p in with_skills), with_skills
    newest = _plans(engine, lambda: service.verified_cutoff(db))
    assert newest and all("COVERING INDEX ix_jobs_live_scan" in p for _, p in newest), newest


def test_a_filter_on_the_text_finds_its_rows_through_the_same_index(db, engine):
    # Not "covering": the statement names the description, for the rows whose stored answer is
    # not today's (service._stale_text_column) or, for remote_scope, for the remote rows. The
    # index still finds the rows, and SQLite fetches a row from the table only when it reads
    # that column of it.
    for filters in (dict(seniority=["senior"]), dict(entry_level=True), dict(remote_scope="country_locked")):
        plans = _scan_plans(db, engine, **filters)
        assert plans and all("USING INDEX ix_jobs_live_scan" in p for p in plans), (filters, plans)


def test_one_employer_is_a_range_of_the_employer_index(db, engine):
    plans = _plans(engine, lambda: service.get_company_info(db, "acme", now=NOW))
    assert len(plans) >= 6
    # Every one from an index alone, and the employer's own figures from its range of it.
    assert all("COVERING INDEX" in p for _, p in plans), plans
    own = [p for s, p in plans if "jobs.company_id = ?" in s]
    assert len(own) >= 6 and all("COVERING INDEX ix_jobs_company (company_id=?" in p for p in own), own


def test_a_search_naming_no_skill_never_reads_the_tag_vocabulary(db, engine):
    assert _plans(engine, lambda: service.skill_diagnostics(db, None, [])) == []
    assert service.skill_diagnostics(db, None, []) == ([], {})
    asked = _plans(engine, lambda: service.skill_diagnostics(db, ["python"], ["kubernets"]))
    assert len(asked) == 1 and "SELECT DISTINCT jobs.skills" in asked[0][0]
    assert service.skill_diagnostics(db, ["python", "kubernets"], None)[0] == ["kubernets"]


# --- and nothing about an answer changed ------------------------------------------------------
def test_equal_scores_fall_in_the_order_the_table_holds_them(db):
    ranked = service._filter_and_rank(db, None, None, None, None, ROWS, NOW)
    assert len(ranked) > 500
    place = {jid: n for n, (jid,) in enumerate(db.execute(text("SELECT id FROM jobs ORDER BY rowid")))}
    by_score: dict[float, list[int]] = {}
    for job, score in ranked:
        by_score.setdefault(score, []).append(place[job.id])
    assert max(len(v) for v in by_score.values()) >= 5          # the fixture does produce ties
    assert all(v == sorted(v) for v in by_score.values())
    # The index itself is in the opposite order, so this is not an accident of the plan.
    index_order = [place[jid] for (jid,) in db.execute(text(
        "SELECT id FROM jobs INDEXED BY ix_jobs_live_scan WHERE delisted_at IS NULL ORDER BY verified_at"))]
    assert index_order == sorted(index_order, reverse=True)


def test_an_index_changes_no_answer(engine, bare_engine):
    """The whole session of `_every_tool`, on the same rows with the indexes and without them."""
    answers = []
    for eng in (engine, bare_engine):
        with Session(eng, future=True) as s:
            answers.append(json.dumps(_every_tool(s), ensure_ascii=False, sort_keys=True, default=str))
            s.rollback()
    assert answers[0] == answers[1]
    assert len(answers[0]) > 200_000


# --- the snapshot ------------------------------------------------------------------------------
def test_the_snapshot_carries_tables_only_in_table_order(tmp_path):
    from openhire.pipeline.snapshot import build_snapshot

    src = tmp_path / "src.db"
    _build(src, indexed=True).dispose()
    gz, out = tmp_path / "snap.db.gz", tmp_path / "snap.db"
    build_snapshot(str(src), str(gz))
    out.write_bytes(gzip.decompress(gz.read_bytes()))
    a, b = sqlite3.connect(src), sqlite3.connect(out)
    try:
        assert [n for (n,) in b.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL")] == []
        assert ([i for (i,) in b.execute("SELECT id FROM jobs ORDER BY rowid")]
                == [i for (i,) in a.execute("SELECT id FROM jobs ORDER BY rowid")])
    finally:
        a.close()
        b.close()


def test_the_weekly_read_takes_an_employers_rows_in_table_order(engine):
    """Relist detection keeps the first of two closed postings of one title taken down at the
    same moment (pipeline.ingest._insert_new): the order it meets them in is the table's."""
    from openhire.ats.base import FetchResult, JobRecord
    from openhire.pipeline.extract import HeuristicExtractor
    from openhire.pipeline.ingest import IngestStats, ingest_company

    with Session(engine, future=True) as s:
        company = s.get(Company, "acme")
        record = JobRecord(ats_job_id="0", title="Senior Perception Engineer", description_raw="row 0.",
                           apply_channel="https://job-boards.greenhouse.io/acme/jobs/0", location="上海")
        plans = _plans(engine, lambda: ingest_company(
            s, company, FetchResult(ok=True, status=200, records=[record], complete=False),
            HeuristicExtractor(), IngestStats(), now=NOW))
        s.rollback()
    whole = [st for st, _ in plans if "jobs.description_raw" in st and "jobs.company_id = ?" in st]
    assert whole and all(st.rstrip().endswith("ORDER BY jobs.rowid") for st in whole), whole
