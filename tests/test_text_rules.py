"""The answers a search filters on in a posting's text are stored beside the row (0.9.4).

Level, years asked for, hiring track, open to new graduates: until 0.9.4 a search that filters
on them ran the rules over every live description at query time, about 3.5 ms a row, so an
entry-level search on the 2026-11-30 index (25,706 live rows) took about two minutes
(reports/163, section five). The rules are the same; their answers are now written on the
row and a scan reads them.

What is pinned here:
- the stored answer is exactly what the rules say, and a search gives the same result with
  it, without it, and with one another version of the rules wrote;
- a scan over stamped rows never runs the rules and never fetches a description;
- a stored answer cannot outlive its text: an ORM write clears it, ingest stamps again, and
  the weekly pass catches a change made in plain SQL;
- an index built before 0.9.4 opens and answers; the snapshot carries the answers; the
  weekly workflow stores them before it builds the snapshot.
"""

from __future__ import annotations

import datetime as dt
import gzip
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from openhire import service
from openhire.ats.base import FetchResult, JobRecord
from openhire.db.models import Base, Company, Job
from openhire.pipeline import extract, text_rules
from openhire.pipeline.extract import HeuristicExtractor
from openhire.pipeline.ingest import IngestStats, ingest_company
from openhire.pipeline.snapshot import build_snapshot

NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)
ROOT = Path(__file__).resolve().parents[1]

# (title, description, remote_policy, location, salary_min). Varied on purpose: levels the
# title names and levels only the text gives, years asked for, campus and intern tracks,
# text that says nothing, no text at all, both languages.
POSTINGS = [
    ("Senior Perception Engineer", "Requirements: 5+ years of experience in robotics. Bachelor's degree required.", "onsite", "San Jose, United States", 180000),
    ("Perception Engineer", "We need 3+ years of experience with point clouds.", "onsite", "San Jose, United States", 150000),
    ("Software Engineer", "No experience required. New grads welcome.", "remote", "Remote", 120000),
    ("Software Engineer, New Grad 2027", "Join our university graduate program.", "onsite", "Boston, United States", 125000),
    ("算法实习生", "面向2027届在校生，实习期不少于三个月。", "onsite", "上海", None),
    ("机器人算法工程师", "任职要求：3年以上相关工作经验，硕士及以上学历。", "onsite", "北京", None),
    ("机器人算法工程师（校招）", "面向应届毕业生，接受校招生。", "onsite", "深圳", None),
    ("Engineering Manager, Planning", "You will lead a team of eight engineers. 8+ years of experience.", "hybrid", "Pittsburgh, United States", 230000),
    ("Robotics Engineer", "You will manage a team of five engineers, with direct reports. 6+ years of experience.", "onsite", "Austin, United States", 200000),
    ("Junior Data Analyst", "", "remote", "Remote - United States", 90000),
    ("Staff Software Engineer", None, "remote", "Remote", 260000),
    ("Controls Engineer", "Design controllers for legged robots.", "remote", "Remote, Worldwide", 140000),
    ("Controls Engineer II", "Minimum of 2 years of experience. This role is US-based.", "remote", "Remote", 145000),
    ("Mechanical Technician", "1+ years of experience preferred. High school diploma.", "onsite", "Detroit, United States", 60000),
    ("Director of Hardware", "15+ years of experience.", "onsite", "Fremont, United States", 320000),
    ("测试工程师", "本科及以上学历，1-3年测试经验。", "onsite", "苏州", None),
    ("Research Scientist", "PhD in robotics or a related field. No industry experience needed.", "hybrid", "Zurich, Switzerland", None),
    ("Field Service Engineer", "Experienced hires only: 4 years of field work.", "onsite", "Tokyo, Japan", None),
]


def _job(i: int, row: tuple, **kw) -> Job:
    title, description, remote, location, salary = row
    posted = NOW - dt.timedelta(days=i + 1)
    return Job(id=f"acme:{i}", company_id="acme", title=title, description_raw=description, skills=["python"],
               remote_policy=remote, location=location, first_seen_at=posted, verified_at=NOW, posted_at=posted,
               source="ats_public_api", content_hash=f"h{i}", ghost_score=0.0,
               salary_min=salary, salary_max=int(salary * 1.3) if salary else None,
               salary_currency="USD" if salary else None, salary_period="annual",
               apply_channel=f"https://job-boards.greenhouse.io/acme/jobs/{i}", **kw)


@pytest.fixture()
def engine(tmp_path):
    eng = create_engine(f"sqlite+pysqlite:///{tmp_path / 'index.db'}", future=True)
    Base.metadata.create_all(eng)
    with Session(eng, future=True) as s:
        s.add(Company(id="acme", name="Acme", ats_vendor="greenhouse", ats_tenant="acme", last_crawled_at=NOW))
        s.add_all([_job(i, row) for i, row in enumerate(POSTINGS)])
        s.commit()
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    with Session(engine, future=True) as s:
        yield s


def _rank(db, **kw) -> list[tuple[str, float]]:
    return [(j.id, round(score, 9)) for j, score in service._filter_and_rank(db, None, None, None, None, 100, NOW, **kw)]


def _answers(db) -> dict:
    """Every answer that depends on the text rules, in one comparable value."""
    count = lambda **kw: service._count_matches(db, None, None, None, None, NOW, **kw)  # noqa: E731
    out = {
        "senior": _rank(db, seniority=["senior"]),
        "manager": _rank(db, seniority=["manager"]),
        "unknown": _rank(db, seniority=["unknown"]),
        "junior end": _rank(db, seniority=["intern", "junior", "unknown"]),
        "entry": _rank(db, entry_level=True),
        "entry + junior end": _rank(db, entry_level=True, seniority=["intern", "junior", "unknown"]),
        "entry in a place": _rank(db, entry_level=True, location="United States"),
        "says nothing about graduates": count(also=lambda rules: rules["entry"] is None),
        "names no level": count(location="United States", also=lambda rules: rules["level"] == "unknown"),
        "relax": service._relax_counts(db, now=NOW, seniority=["director"], location="上海"),
        "worldwide": _rank(db, remote_scope="worldwide"),
        "country locked": _rank(db, remote_scope="country_locked"),
        "scope unknown, senior": _rank(db, remote_scope="unknown", seniority=["staff"]),
    }
    totals: dict = {}
    rows = service.search_jobs(db, entry_level=True, limit=50, now=NOW, total_out=totals)
    out["search"] = ([r["job_id"] for r in rows], totals)
    for label, kw in (("3 years and up", dict(years_min=3)), ("under 3 years", dict(years_max=2)),
                      ("senior, 5 and up", dict(seniority=["senior"], years_min=5))):
        bench = service.salary_benchmark(db, "USD", **kw)
        out["pay " + label] = (bench["postings"], bench["employers"], bench["annual_low"], bench["annual_high"])
    return out


def _stamp_all(db) -> dict:
    done = text_rules.stamp_stale(db)
    db.expire_all()
    return done


def _stored(db) -> dict[str, tuple]:
    return {i: (v, r) for i, v, r in db.execute(select(Job.id, Job.text_rules_v, Job.text_rules))}


# --- the stored answer is the rules' answer ------------------------------------------------
def test_what_is_stored_is_what_the_rules_say():
    seen = {"level": set(), "entry": set(), "hire_track": set(), "min_years": set()}
    for title, description, *_ in POSTINGS:
        got = text_rules.compute(title, description)
        req = extract.requirements_from_text(title, description)
        assert got == {"level": extract.seniority_for(title, description), "min_years": req["min_years"],
                       "hire_track": req["hire_track"], "entry": req["entry_level"]}
        back = text_rules.decode(text_rules.encode(got, title, description))
        assert {k: back[k] for k in text_rules.FIELDS} == got
        for k in seen:
            seen[k].add(got[k])
    # The postings above are not all alike, or the comparisons below would prove nothing.
    assert {"senior", "manager", "unknown", "junior", "intern", "director", "staff"} <= seen["level"]
    assert seen["entry"] == {True, False, None}
    assert {"campus", "experienced"} <= seen["hire_track"] and len(seen["min_years"]) >= 5


def test_the_version_follows_the_rule_source_and_nothing_else():
    source = Path(extract.__file__).read_bytes()
    assert text_rules.RULES_VERSION == text_rules.version_of(source)
    assert len(text_rules.RULES_VERSION) == 12
    assert text_rules.version_of(b"a = 1\r\nb = 2\r\n") == text_rules.version_of(b"a = 1\nb = 2\n")
    assert text_rules.version_of(b"a = 1\nb = 2\n") != text_rules.version_of(b"a = 1\nb = 3\n")


def test_an_answer_of_another_version_or_unreadable_is_no_answer():
    stored = text_rules.encode(text_rules.compute("Engineer", "3+ years of experience required."), "Engineer", "x")
    assert text_rules.cached(text_rules.RULES_VERSION, stored)["min_years"] == 3
    assert text_rules.cached("0123456789ab", stored) is None
    assert text_rules.cached(None, stored) is None
    for broken in (None, "", "not json", "[1, 2]", '{"level": "senior"}'):
        assert text_rules.cached(text_rules.RULES_VERSION, broken) is None


def test_without_readable_rule_source_nothing_is_stored_as_fresh_and_nothing_is_trusted(db, monkeypatch):
    from_text = _answers(db)
    monkeypatch.setattr(text_rules, "RULES_VERSION", text_rules.UNREADABLE)
    # The passes do nothing at all (a server would otherwise redo them at every start) ...
    assert text_rules.stamp_stale(db) == {"checked": 0, "stamped": 0, "fresh": 0}
    assert text_rules.stamp_stale(db, verify_text=False) == {"checked": 0, "stamped": 0, "fresh": 0}
    # ... and a row stamped at ingest carries no version.
    job = db.get(Job, "acme:0")
    text_rules.stamp(job)
    db.commit()
    assert all(v is None for v, _ in _stored(db).values())
    assert text_rules.cached(text_rules.UNREADABLE, _stored(db)["acme:0"][1]) is None
    db.execute(text("UPDATE jobs SET text_rules_v = 'unreadable', text_rules = :w"),
               {"w": text_rules.encode({"level": "director", "min_years": 30, "hire_track": "campus", "entry": True}, "x", "y")})
    db.commit()
    assert _answers(db) == from_text


# --- a search answers the same with and without them ---------------------------------------
def test_a_search_answers_the_same_from_the_text_and_from_the_stored_answers(db, monkeypatch):
    from_text = _answers(db)
    assert from_text["entry"] and from_text["senior"] and from_text["junior end"] and from_text["country locked"]
    assert from_text["says nothing about graduates"][1] > 0 and from_text["pay 3 years and up"][0] > 0

    done = _stamp_all(db)
    assert done == {"checked": len(POSTINGS), "stamped": len(POSTINGS), "fresh": 0}

    def never(*a, **k):
        raise AssertionError("a scan over stamped rows ran the rules on a description")

    monkeypatch.setattr(text_rules, "compute", never)
    monkeypatch.setattr(text_rules, "FromText", never)
    assert _answers(db) == from_text


def test_a_row_without_a_stored_answer_pays_only_for_what_the_filter_reads(db, monkeypatch):
    """Read at query time, a search on the level alone must not also read the requirements:
    that is ten times the work (11.7 s against 72 s on the 2026-11-30 index)."""
    for title, description, *_ in POSTINGS:
        lazy, whole = text_rules.FromText(title, description), text_rules.compute(title, description)
        assert {k: lazy[k] for k in text_rules.FIELDS} == whole

    def never(*a, **k):
        raise AssertionError("a search on the level read the requirements")

    monkeypatch.setattr(extract, "requirements_from_text", never)
    assert _rank(db, seniority=["senior"]) and _rank(db, seniority=["manager"])
    assert service._count_matches(db, None, None, None, None, NOW, also=lambda rules: rules["level"] == "unknown")[1] > 0


def test_a_scan_over_stamped_rows_fetches_no_description(db, engine):
    stale = select(Job.id, service._stale_text_column())
    assert all(t is not None for i, t in db.execute(stale) if i != "acme:10")   # row 10 has no text at all
    _stamp_all(db)
    assert all(t is None for _, t in db.execute(stale))

    # And the scan's own statement asks for the text only through that column.
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        service._count_matches(db, None, None, None, None, NOW, entry_level=True, seniority=["junior"])
    finally:
        event.remove(engine, "before_cursor_execute", record)
    scans = [s for s in seen if "FROM jobs" in s and "text_rules_v" in s]
    assert scans and all("CASE WHEN" in s and "jobs.description_raw AS" not in s for s in scans), scans


def test_answers_another_version_wrote_are_not_used(db):
    from_text = _answers(db)
    _stamp_all(db)
    wrong = text_rules.encode({"level": "director", "min_years": 30, "hire_track": "campus", "entry": True}, "x", "y")
    db.execute(text("UPDATE jobs SET text_rules_v = '0123456789ab', text_rules = :w"), {"w": wrong})
    db.commit()
    assert _answers(db) == from_text


def test_an_unreadable_answer_falls_back_to_the_text(db):
    from_text = _answers(db)
    _stamp_all(db)
    db.execute(text("UPDATE jobs SET text_rules = 'not json' WHERE id IN ('acme:0', 'acme:2', 'acme:8')"))
    db.execute(text("UPDATE jobs SET text_rules = NULL WHERE id IN ('acme:5', 'acme:7')"))
    db.commit()
    assert _answers(db) == from_text


def test_a_fresh_stored_answer_is_what_the_scan_reads(db):
    """The other half of the proof: the scan reads the row's stored answer, so one written by
    today's version is believed. (That is why every writer of the text must clear it.)"""
    _stamp_all(db)
    assert "acme:1" not in [i for i, _ in _rank(db, seniority=["director"])]
    planted = text_rules.encode({"level": "director", "min_years": None, "hire_track": "unknown", "entry": None},
                                *POSTINGS[1][:2])
    db.execute(text("UPDATE jobs SET text_rules = :w WHERE id = 'acme:1'"), {"w": planted})
    db.commit()
    assert "acme:1" in [i for i, _ in _rank(db, seniority=["director"])]


def test_remote_scope_reads_only_remote_rows_and_decides_as_before(db, engine):
    expected: dict[str, list[str]] = {}
    for job in db.execute(select(Job)).scalars():
        scope, _ = service.classify_remote(job.remote_policy, job.location, job.description_raw)
        if scope:
            expected.setdefault(scope, []).append(job.id)
    assert {"worldwide", "country_locked", "unknown"} <= set(expected)
    for scope, ids in expected.items():
        assert sorted(i for i, _ in _rank(db, remote_scope=scope)) == sorted(ids)

    seen: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda c, cur, statement, *a: seen.append(statement))
    service._count_matches(db, None, None, None, None, NOW, remote_scope="worldwide")
    scan = [s for s in seen if "FROM jobs" in s and "description_raw" in s]
    assert scan and all("remote_policy = ?" in s for s in scan)


# --- a stored answer cannot outlive its text -------------------------------------------------
def test_writing_the_title_or_the_description_clears_the_stored_version(db):
    _stamp_all(db)
    job = db.get(Job, "acme:1")
    assert job.text_rules_v == text_rules.RULES_VERSION
    job.title = job.title                      # the same value: nothing changed
    assert job.text_rules_v == text_rules.RULES_VERSION
    job.description_raw = "Now asks for 7+ years of experience."
    assert job.text_rules_v is None
    db.commit()

    # A row whose attributes are not loaded yet (after a commit) is cleared just the same.
    other = db.get(Job, "acme:0")
    db.commit()
    other.title = "Principal Perception Engineer"
    db.commit()
    assert _stored(db)["acme:0"][0] is None and _stored(db)["acme:1"][0] is None

    # Read from the text until someone stamps them: the new words decide at once.
    assert service.salary_benchmark(db, "USD", years_min=7, years_max=7)["postings"] == 1
    assert "acme:0" not in [i for i, _ in _rank(db, seniority=["senior"])]


def _rec(job_id: str, title: str, desc: str) -> JobRecord:
    return JobRecord(ats_job_id=job_id, title=title, description_raw=desc,
                     apply_channel=f"https://job-boards.greenhouse.io/acme/jobs/{job_id}",
                     location="San Jose, United States", remote_hint="onsite")


def _ingest(db, records, now) -> None:
    ingest_company(db, db.get(Company, "acme"), FetchResult(ok=True, status=200, records=records),
                   HeuristicExtractor(), IngestStats(), now=now)
    db.commit()


def test_ingest_stamps_a_new_posting_and_stamps_again_when_its_text_changes(db):
    _ingest(db, [_rec("n1", "Motion Planning Engineer", "2+ years of experience required.")], NOW)
    version, stored = _stored(db)["acme:n1"]
    first = text_rules.cached(version, stored)
    assert first["min_years"] == 2
    assert first["h"] == text_rules.text_digest("Motion Planning Engineer", "2+ years of experience required.")

    # Same text again: the row is not rewritten.
    _ingest(db, [_rec("n1", "Motion Planning Engineer", "2+ years of experience required.")], NOW + dt.timedelta(days=1))
    assert _stored(db)["acme:n1"] == (version, stored)

    _ingest(db, [_rec("n1", "Motion Planning Engineer", "6+ years of experience required.")], NOW + dt.timedelta(days=2))
    version, stored = _stored(db)["acme:n1"]
    again = text_rules.cached(version, stored)
    assert again["min_years"] == 6
    assert again == {"h": text_rules.text_digest("Motion Planning Engineer", "6+ years of experience required."),
                     **text_rules.compute("Motion Planning Engineer", "6+ years of experience required.")}


def test_the_weekly_pass_is_idempotent_and_catches_a_change_made_in_plain_sql(db):
    db.execute(text("UPDATE jobs SET delisted_at = :t WHERE id = 'acme:3'"), {"t": NOW.isoformat()})
    db.commit()
    live = len(POSTINGS) - 1
    assert text_rules.stamp_stale(db) == {"checked": live, "stamped": live, "fresh": 0}
    assert _stored(db)["acme:3"] == (None, None)          # a scan never reads a delisted row
    assert text_rules.stamp_stale(db) == {"checked": live, "stamped": 0, "fresh": live}

    # A cleaning script writes with plain SQL: no ORM event, the version still says "fresh".
    db.execute(text("UPDATE jobs SET description_raw = '9+ years of experience required.' WHERE id = 'acme:1'"))
    db.commit()
    assert text_rules.stamp_stale(db) == {"checked": live, "stamped": 1, "fresh": live - 1}
    assert text_rules.cached(*_stored(db)["acme:1"])["min_years"] == 9

    assert text_rules.stamp_stale(db, every_row=True) == {"checked": live + 1, "stamped": 1, "fresh": live}
    assert _stored(db)["acme:3"][0] == text_rules.RULES_VERSION


def test_the_cheap_pass_reads_only_rows_without_todays_version(db):
    assert text_rules.stamp_stale(db, verify_text=False)["stamped"] == len(POSTINGS)
    db.execute(text("UPDATE jobs SET text_rules_v = NULL WHERE id = 'acme:4'"))
    db.execute(text("UPDATE jobs SET text_rules_v = '0123456789ab' WHERE id = 'acme:6'"))
    # Changed behind the ORM's back: the cheap pass does not look (the weekly pass does).
    db.execute(text("UPDATE jobs SET description_raw = '9+ years of experience required.' WHERE id = 'acme:1'"))
    db.commit()
    assert text_rules.stamp_stale(db, verify_text=False) == {"checked": 2, "stamped": 2, "fresh": 0}
    assert text_rules.stamp_stale(db, verify_text=False) == {"checked": 0, "stamped": 0, "fresh": 0}
    assert text_rules.stamp_stale(db)["stamped"] == 1


# --- a local server stores them on its own index ---------------------------------------------
@pytest.fixture()
def own_index(tmp_path, monkeypatch, engine):
    """The module's index as the process's own (what `ohp serve` opens)."""
    from openhire import config
    from openhire.db import session as session_mod

    engine.dispose()
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite+pysqlite:///{(tmp_path / 'index.db').as_posix()}")
    session_mod.dispose_engine()
    yield session_mod
    session_mod.dispose_engine()


def test_a_local_server_stores_the_answers_of_its_own_index_after_start(own_index, monkeypatch, capsys):
    from openhire import mcp_server

    ready = threading.Event()
    ready.set()
    monkeypatch.setattr(mcp_server, "_INDEX_READY", ready)
    mcp_server._warm_text_rules()
    with own_index.session_scope() as s:
        assert all(v == text_rules.RULES_VERSION for v, _ in _stored(s).values())
    assert f"stored the text rules of {len(POSTINGS)} postings" in capsys.readouterr().err
    mcp_server._warm_text_rules()              # nothing left to do, nothing said
    assert capsys.readouterr().err == ""


def test_the_background_pass_never_takes_the_server_down(own_index, monkeypatch, capsys):
    from sqlalchemy.exc import OperationalError

    from openhire import mcp_server

    ready = threading.Event()
    ready.set()
    monkeypatch.setattr(mcp_server, "_INDEX_READY", ready)
    monkeypatch.setattr(mcp_server.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def locked_twice(session, **kw):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise OperationalError("UPDATE jobs", {}, Exception("database is locked"))
        return {"checked": 0, "stamped": 0, "fresh": 0}

    monkeypatch.setattr(text_rules, "stamp_stale", locked_twice)
    mcp_server._warm_text_rules()              # waits for the other writer and tries again
    assert calls["n"] == 3

    def broken(session, **kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(text_rules, "stamp_stale", broken)
    mcp_server._warm_text_rules()
    assert "could not store text rules (RuntimeError: disk full)" in capsys.readouterr().err


def test_only_a_local_server_starts_the_background_pass(monkeypatch):
    from openhire import mcp_server

    started: list[str] = []

    class Recorder:
        def __init__(self, target=None, name=None, daemon=None):
            self.name, self.daemon = name, daemon

        def start(self):
            started.append(self.name)
            assert self.daemon is True

    monkeypatch.setattr(mcp_server.threading, "Thread", Recorder)
    monkeypatch.delenv("OPENHIRE_NO_AUTO_BOOTSTRAP", raising=False)
    monkeypatch.delenv("OPENHIRE_HOSTED", raising=False)
    mcp_server._start_text_rules_warmup()
    assert started == ["openhire-text-rules"]

    monkeypatch.setenv("OPENHIRE_HOSTED", "1")       # a tenth of a core: answers come with the snapshot
    mcp_server._start_text_rules_warmup()
    monkeypatch.delenv("OPENHIRE_HOSTED")
    monkeypatch.setenv("OPENHIRE_NO_AUTO_BOOTSTRAP", "1")
    mcp_server._start_text_rules_warmup()
    assert started == ["openhire-text-rules"]

    source = Path(mcp_server.__file__).read_text(encoding="utf-8")
    assert source.index("    _start_bootstrap()  #") < source.index("    _start_text_rules_warmup()  #") < source.index("    mcp.run(transport=transport)")


# --- old indexes, the snapshot, the command, the workflow ------------------------------------
def test_an_index_built_before_these_columns_opens_and_answers(tmp_path, monkeypatch, engine, db):
    from_text = _answers(db)
    old = tmp_path / "old.db"
    engine.dispose()
    shutil.copy(tmp_path / "index.db", old)
    con = sqlite3.connect(old)
    con.execute("ALTER TABLE jobs DROP COLUMN text_rules_v")
    con.execute("ALTER TABLE jobs DROP COLUMN text_rules")
    con.commit()
    con.close()

    from openhire import config
    from openhire.db import session as session_mod

    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite+pysqlite:///{old.as_posix()}")
    session_mod.dispose_engine()
    try:
        session_mod.init_db()
        with session_mod.session_scope() as s:
            assert _stored(s)["acme:0"] == (None, None)
            assert _answers(s) == from_text

        from typer.testing import CliRunner

        from openhire.cli import app

        res = CliRunner().invoke(app, ["text-rules"])
        assert res.exit_code == 0, res.output
        assert f"新算 {len(POSTINGS)} 条" in res.output and text_rules.RULES_VERSION in res.output
        res = CliRunner().invoke(app, ["text-rules"])
        assert res.exit_code == 0 and "新算 0 条" in res.output and f"已是最新 {len(POSTINGS)} 条" in res.output
        with session_mod.session_scope() as s:
            assert all(v == text_rules.RULES_VERSION for v, _ in _stored(s).values())
            assert _answers(s) == from_text
    finally:
        session_mod.dispose_engine()


def test_the_snapshot_carries_the_stored_answers(tmp_path, db, engine):
    _stamp_all(db)
    db.close()
    engine.dispose()
    out = tmp_path / "openhire-index.db.gz"
    build_snapshot(str(tmp_path / "index.db"), str(out))
    unpacked = tmp_path / "unpacked.db"
    with gzip.open(out, "rb") as src, open(unpacked, "wb") as dst:
        shutil.copyfileobj(src, dst)
    con = sqlite3.connect(unpacked)
    rows = con.execute("SELECT id, title, description_raw, text_rules_v, text_rules FROM jobs").fetchall()
    con.close()
    assert len(rows) == len(POSTINGS)
    for _, title, description, version, stored in rows:
        assert text_rules.cached(version, stored) == {"h": text_rules.text_digest(title, description),
                                                      **text_rules.compute(title, description)}


def test_the_weekly_workflow_stores_them_after_every_writer_and_before_the_snapshot():
    steps = (ROOT / ".github" / "workflows" / "refresh-snapshot.yml").read_text(encoding="utf-8")
    at = steps.index("run: ohp text-rules")
    for before in ("ohp ingest --all", "scripts/clean_skill_noise.py", "scripts/clean_empty_jd.py", "run: ohp reclassify-hr"):
        assert steps.index(before) < at, before
    assert at < steps.index("ohp snapshot-build")


def test_the_schema_file_names_the_two_columns():
    ddl = (ROOT / "src" / "openhire" / "db" / "schema.sql").read_text(encoding="utf-8")
    assert "text_rules_v" in ddl and "\n  text_rules  " in ddl


# The rules the PUBLIC snapshot's stored answers were written with (the digest of
# pipeline/extract.py). The hosted endpoint does not store answers itself: it has a tenth of
# a core, so it reads the ones the snapshot brings. After a release that changes the rule
# file, every answer in the published snapshot is out of date and the hosted endpoint is back
# on the slow path (minutes for an entry-level search) until a snapshot is built with the new
# rules. This test goes red on any edit to pipeline/extract.py, so that the edit is followed
# by that rebuild and not by a week of slow searches.
RULES_THE_PUBLIC_SNAPSHOT_WAS_BUILT_WITH = "41576f3591e0"


def test_a_change_to_the_rule_file_is_followed_by_a_snapshot_refresh():
    assert text_rules.RULES_VERSION == RULES_THE_PUBLIC_SNAPSHOT_WAS_BUILT_WITH, (
        "pipeline/extract.py changed, so the answers stored in the public snapshot are out of "
        "date for this code. Set RULES_THE_PUBLIC_SNAPSHOT_WAS_BUILT_WITH to "
        f"{text_rules.RULES_VERSION!r} and, once this version is released (PyPI first), run the "
        "snapshot refresh so the hosted endpoint gets answers for the new rules: "
        "gh api -X POST repos/gzchenhao/openhire/actions/workflows/refresh-snapshot.yml/dispatches -f ref=main"
    )


@pytest.mark.parametrize("dash", ["-", "–", "—", "－", "~", "～", "〜", "至", "到"])
def test_a_chinese_year_range_reads_its_lower_bound_whatever_the_dash(dash):
    """Local session, 2026-12-29: "3–5 年" with an en dash read as five years; 57 live postings
    wrote it that way."""
    from openhire.pipeline.extract import requirements_from_text
    assert requirements_from_text(None, f"任职要求\n• 3{dash}5 年 toB 产品经理经验")["min_years"] == 3
    assert requirements_from_text(None, f"3{dash}5年工作经验")["min_years"] == 3
