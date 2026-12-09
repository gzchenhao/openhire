"""Employers the seed list drops are retired, not asked forever (0.9.6, reports/166).

What happened: Citi, Barclays and Fidelity International were moved from the seed list to the
portal directory on 2026-11-30 ("we stop rather than work around it"), and nothing took their
rows out of `companies`, so the weekly run went on asking their boards and counting each
refusal. On 2026-12-07 five boards that had left their vendor (404) plus seven Workday
refusals made twelve failures against a threshold of ten, and the scheduled snapshot did not
publish.

What these pin: `ohp seed` retires what the list no longer carries (removing a row that never
held a posting, closing the postings of a board that no longer exists, leaving alone the
postings of a board we merely stopped reading); the weekly crawl skips a retired employer
while a named one is still read; get_company_info says why; the seed list itself carries the
four boards that moved under their old company ids and none of the four that are gone; and
the one-off repair withdraws the "closed" marks NVIDIA's partial reads left behind.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import sqlite3
from pathlib import Path

from sqlalchemy import select

from openhire import service
from openhire.ats.base import FetchResult, JobRecord
from openhire.db import Company, Job, init_db, session_scope
from openhire.pipeline import ingest as ingest_mod
from openhire.pipeline import seed_runner
from openhire.seed import Candidate, all_candidates, not_indexed
from openhire.seed.candidates import BOARDS_GONE

UTC = dt.timezone.utc
ROOT = Path(__file__).resolve().parents[1]
NOW = dt.datetime(2026, 12, 8, tzinfo=UTC)


def _job(company_id: str, n: int, live: bool = True, when: dt.datetime = NOW - dt.timedelta(days=8)) -> Job:
    return Job(id=f"{company_id}:{n}", company_id=company_id, title=f"Engineer {n}", description_raw="d", skills=[],
               remote_policy="onsite", first_seen_at=when, verified_at=when, source="ats_public_api",
               apply_channel="https://x", content_hash=f"h{company_id}{n}", ghost_score=0.0,
               extraction_source="heuristic", delisted_at=None if live else when)


def _clean():
    init_db()
    with session_scope() as s:
        for t in (Job, Company):
            for row in s.execute(select(t)).scalars():
                s.delete(row)


def _seed_world():
    """Six employers: one still seeded, one whose board is gone, one we stopped reading, one
    dropped that never held a posting, one the user added, one retired that is seeded again."""
    _clean()
    with session_scope() as s:
        s.add(Company(id="openai", name="OpenAI", ats_vendor="ashby", ats_tenant="openai"))
        s.add(Company(id="cursor", name="Cursor", ats_vendor="ashby", ats_tenant="cursor"))
        s.add(Company(id="citi-hk", name="Citi 花旗", ats_vendor="workday", ats_tenant="citi.wd5/2|place=hong kong"))
        s.add(Company(id="barclays-hk", name="Barclays 巴克莱", ats_vendor="workday",
                      ats_tenant="barclays.wd3/External_Career_Site_Barclays|place=hong kong"))
        s.add(Company(id="my-own-board", name="Mine", ats_vendor="lever", ats_tenant="mine", user_added=True))
        s.add(Company(id="cribl", name="Cribl", ats_vendor="ashby", ats_tenant="cribl",
                      retired_at=NOW - dt.timedelta(days=30)))
        s.flush()
        for cid in ("openai", "cursor", "citi-hk", "my-own-board", "cribl"):
            s.add(_job(cid, 1))
            s.add(_job(cid, 2))
        s.add(_job("cursor", 3, live=False))


SEEDED = [Candidate("ashby", "openai", "OpenAI"), Candidate("ashby", "cribl", "Cribl")]


def test_seed_retires_what_the_list_no_longer_carries(monkeypatch):
    _seed_world()
    monkeypatch.setattr(seed_runner, "all_candidates", lambda: SEEDED)
    with session_scope() as s:
        out = seed_runner.retire_dropped(s, NOW)
    assert sorted(out["retired"]) == ["citi-hk", "cursor"]
    assert out["removed"] == ["barclays-hk"], "a dropped employer that never held a posting leaves no row"
    assert out["closed"] == ["cursor (2)"], "only a board that no longer exists has its postings closed"
    assert out["returned"] == ["cribl"]
    as_utc = lambda d: d.replace(tzinfo=UTC) if d.tzinfo is None else d
    with session_scope() as s:
        assert as_utc(s.get(Company, "cursor").retired_at) == NOW
        assert all(j.delisted_at is not None for j in s.execute(select(Job).where(Job.company_id == "cursor")).scalars())
        # An employer we stopped reading: its postings are not known to be closed, so they are
        # left as last read and pass out of "live" by the 30-day rule.
        assert as_utc(s.get(Company, "citi-hk").retired_at) == NOW
        assert all(j.delisted_at is None for j in s.execute(select(Job).where(Job.company_id == "citi-hk")).scalars())
        assert s.get(Company, "barclays-hk") is None
        assert s.get(Company, "openai").retired_at is None and s.get(Company, "cribl").retired_at is None
        mine = s.get(Company, "my-own-board")
        assert mine is not None and mine.retired_at is None, "the user's own board is never retired"
    with session_scope() as s:
        again = seed_runner.retire_dropped(s, NOW + dt.timedelta(days=7))
    assert again == {"retired": [], "removed": [], "closed": [], "returned": []}, "idempotent"
    with session_scope() as s:
        assert as_utc(s.get(Company, "cursor").retired_at) == NOW, "the first retirement date stands"


def test_ohp_seed_runs_the_retirement_and_reports_it(monkeypatch):
    _seed_world()
    monkeypatch.setattr(seed_runner, "all_candidates", lambda: SEEDED)

    async def fetch_all(refs, on_result=None, probe=False):
        return {r.id: FetchResult(ok=True, status=200, records=[
            JobRecord(ats_job_id="1", title="t", description_raw="d", apply_channel="https://x",
                      location=None, remote_hint=None)]) for r in refs}

    monkeypatch.setattr(seed_runner, "fetch_all", fetch_all)
    stats = seed_runner.seed_companies()
    assert sorted(stats.retirement["retired"]) == ["citi-hk", "cursor"] and stats.retirement["removed"] == ["barclays-hk"]


def test_a_repointed_employer_is_a_board_never_read(monkeypatch):
    """`ohp seed` clears last_crawled_at when the board changes: ingest reads that as "first
    read of this board", when a new id is not a re-post (tests/test_partial_reads.py)."""
    _clean()
    with session_scope() as s:
        s.add(Company(id="shieldai", name="Shield AI", ats_vendor="lever", ats_tenant="shieldai", last_crawled_at=NOW))
        s.add(Company(id="openai", name="OpenAI", ats_vendor="ashby", ats_tenant="openai", last_crawled_at=NOW))
    monkeypatch.setattr(seed_runner, "all_candidates",
                        lambda: [Candidate("ashby", "shield", "Shield AI", "shieldai"), Candidate("ashby", "openai", "OpenAI")])

    async def fetch_all(refs, on_result=None, probe=False):
        return {r.id: FetchResult(ok=True, status=200, records=[
            JobRecord(ats_job_id="1", title="t", description_raw="d", apply_channel="https://x",
                      location=None, remote_hint=None)]) for r in refs}

    monkeypatch.setattr(seed_runner, "fetch_all", fetch_all)
    seed_runner.seed_companies()
    with session_scope() as s:
        moved = s.get(Company, "shieldai")
        assert (moved.ats_vendor, moved.ats_tenant) == ("ashby", "shield") and moved.last_crawled_at is None
        assert moved.board_since is not None, "the day the board changed is kept for relist detection"
        same = s.get(Company, "openai")
        assert same.last_crawled_at is not None, "an unchanged board keeps its crawl time"
        assert same.board_since is None, "an employer that did not move has no such line"


def test_the_weekly_crawl_skips_a_retired_employer_and_a_named_one_is_still_read(monkeypatch):
    _clean()
    with session_scope() as s:
        s.add(Company(id="openai", name="OpenAI", ats_vendor="ashby", ats_tenant="openai"))
        s.add(Company(id="citi-hk", name="Citi 花旗", ats_vendor="workday", ats_tenant="citi.wd5/2|place=hong kong",
                      retired_at=NOW))
    asked: list[list[str]] = []

    async def fetch_all(refs, on_result=None, probe=False):
        asked.append(sorted(r.id for r in refs))
        return {r.id: FetchResult(ok=True, status=200, records=[]) for r in refs}

    monkeypatch.setattr(ingest_mod, "fetch_all", fetch_all)
    stats = ingest_mod.run_ingest(respect_interval=False)
    assert asked == [["openai"]] and stats.companies_failed == 0
    ingest_mod.run_ingest()                                   # the freshness loop skips it too
    assert asked[-1] == ["openai"]
    ingest_mod.run_ingest(company_ids=["citi-hk"], respect_interval=False)
    assert asked[-1] == ["citi-hk"], "naming the employer still reads it (refresh_index, --company)"


def test_company_info_says_why_a_retired_employer_is_no_longer_read():
    _clean()
    with session_scope() as s:
        s.add(Company(id="cursor", name="Cursor", ats_vendor="ashby", ats_tenant="cursor", retired_at=NOW))
        s.add(Company(id="citi-hk", name="Citi 花旗", ats_vendor="workday", ats_tenant="citi.wd5/2|place=hong kong",
                      retired_at=NOW))
        s.add(Company(id="openai", name="OpenAI", ats_vendor="ashby", ats_tenant="openai"))
        s.flush()
        for cid in ("cursor", "citi-hk", "openai"):
            s.add(_job(cid, 1, live=cid != "cursor"))
    with session_scope() as s:
        gone = service.get_company_info(s, "cursor", now=NOW)["no_longer_read"]
        assert gone["why"] == "board_gone" and gone["since"] == "2026-12-08"
        assert "404" in gone["zh"] and "不说明公司不招人" in gone["zh"] and "says nothing about whether" in gone["en"]
        stopped = service.get_company_info(s, "citi-hk", now=NOW)["no_longer_read"]
        assert stopped["why"] == "stopped_reading" and stopped["portal"]["id"] == "citi-hk"
        assert "HTTP 429" in stopped["en"]
        assert "no_longer_read" not in service.get_company_info(s, "openai", now=NOW)


def test_refresh_index_reports_a_partial_read(monkeypatch):
    _clean()
    with session_scope() as s:
        s.add(Company(id="nvidia", name="NVIDIA", ats_vendor="workday", ats_tenant="nvidia.wd5/NVIDIAExternalCareerSite"))
        s.flush()
        s.add(_job("nvidia", 1))
        s.add(_job("nvidia", 2))

    async def fetch_all(refs, on_result=None, probe=False):
        return {r.id: FetchResult(ok=True, status=200, complete=False, incomplete_reason="HTTP 429 after 1 postings",
                                  records=[JobRecord(ats_job_id="1", title="Engineer 1", description_raw="d",
                                                     apply_channel="https://x", location=None, remote_hint=None)])
                for r in refs}

    monkeypatch.setattr(ingest_mod, "fetch_all", fetch_all)
    with session_scope() as s:
        out = service.refresh_company_index(s, "nvidia", now=NOW)
    assert out["refreshed"] is True and out["jobs_delisted"] == 0 and out["delisted"] == []
    assert out["partial_read"]["boards"] == ["workday:nvidia.wd5/NVIDIAExternalCareerSite (HTTP 429 after 1 postings)"]
    assert "没有任何岗位因此被标为下架" in out["partial_read"]["zh"]
    with session_scope() as s:
        assert s.get(Job, "nvidia:2").delisted_at is None


# --- the seed list itself -----------------------------------------------------
def test_the_four_boards_that_moved_keep_their_company_ids():
    by_slug = {c.slug: c for c in all_candidates()}
    for slug, tenant in (("cribl", "cribl"), ("webflow", "webflow"),
                         ("tutorintelligence", "tutor-intelligence"), ("shieldai", "shield")):
        assert (by_slug[slug].vendor, by_slug[slug].tenant) == ("ashby", tenant), slug
    tenants = {(c.vendor, c.tenant) for c in all_candidates()}
    for old in (("greenhouse", "cribl"), ("greenhouse", "webflow"), ("lever", "tutorintelligence"), ("lever", "shieldai")):
        assert old not in tenants, f"{old} is the board that went quiet"


def test_a_board_that_is_gone_is_not_seeded_and_three_dropped_employers_stay_dropped():
    seeded = {c.slug for c in all_candidates()}
    assert set(BOARDS_GONE) == {"cursor"}
    assert not set(BOARDS_GONE) & seeded, "put an employer back in the seed list and delete its BOARDS_GONE line"
    tenants = {(c.vendor, c.tenant) for c in all_candidates()}
    # Found again on 2026-12-09 and back on the roster under the ids their history carries.
    back = {c.slug: (c.vendor, c.tenant) for c in all_candidates()}
    assert back["abnormalsecurity"] == ("ashby", "Abnormal.ai")
    assert back["mistral"] == ("ashby", "mistral.ai")
    assert back["browserbase"] == ("greenhouse", "browserbaseinc")
    for gone in BOARDS_GONE.values():
        assert (gone.vendor, gone.tenant) not in tenants
        assert gone.last_read <= gone.gone_since <= gone.checked
    for cid in ("citi-hk", "barclays-hk", "fidelity-intl-hk"):
        assert cid not in seeded and not_indexed.by_id(cid) is not None


# --- the one-off repair -------------------------------------------------------
def _load_repair():
    spec = importlib.util.spec_from_file_location("undo_partial_delists", ROOT / "scripts" / "undo_partial_delists.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_repair_withdraws_marks_made_on_partial_lists_and_nothing_else(tmp_path):
    repair = _load_repair()
    db = tmp_path / "x.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, company_id TEXT, delisted_at TEXT, relist_count INT, "
                 "ghost_score REAL, posted_at TEXT, first_seen_at TEXT, verified_at TEXT)")
    rows = [
        ("nvidia:1", "nvidia", "2026-11-17 16:20:00", 0, 0.1, "2026-10-01 00:00:00", "2026-11-03 05:00:00", "2026-11-09 16:00:00"),
        ("nvidia:2", "nvidia", "2026-12-07 16:33:20", 2, 0.9, "2026-10-01 00:00:00", "2026-11-03 05:00:00", "2026-11-30 17:00:00"),
        ("nvidia:3", "nvidia", None, 1, 0.8, None, "2026-11-03 05:00:00", "2026-12-07 16:33:20"),
        ("nvidia:4", "nvidia", "2026-12-14 16:00:00", 0, 0.1, None, "2026-11-03 05:00:00", "2026-12-07 16:33:20"),
        ("state-street-hk:1", "state-street-hk", "2026-12-07 16:33:20", 1, 0.5, None, "2026-11-23 18:00:00", "2026-11-23 18:53:48"),
        ("mongodb:1", "mongodb", "2026-11-17 16:20:00", 3, 0.9, None, "2026-07-10 00:00:00", "2026-11-09 16:00:00"),
    ]
    conn.executemany("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    now = dt.datetime(2026, 12, 8, tzinfo=UTC)

    report = repair.repair(conn, apply=False, now=now)
    assert report == {"nvidia": {"reopened": 2, "relist_reset": 2}, "state-street-hk": {"reopened": 1, "relist_reset": 0}}
    assert conn.execute("SELECT count(*) FROM jobs WHERE delisted_at IS NULL").fetchone()[0] == 1, "report only"

    repair.repair(conn, apply=True, now=now)
    got = {r[0]: r[1:] for r in conn.execute("SELECT id, delisted_at, relist_count, ghost_score, verified_at FROM jobs")}
    assert got["nvidia:1"][0] is None and got["nvidia:2"][0] is None
    assert got["nvidia:2"][1] == 0 and got["nvidia:3"][1] == 0, "a relist needs a sibling known to be closed"
    assert got["nvidia:2"][2] < 0.9, "the score no longer carries the relist term"
    assert got["nvidia:1"][3] == "2026-11-09 16:00:00", "the last day the employer returned it is untouched"
    assert got["nvidia:4"][0] == "2026-12-14 16:00:00", "a mark made after the repair was written stands"
    assert got["state-street-hk:1"][0] is None and got["state-street-hk:1"][1] == 1
    assert got["mongodb:1"] == ("2026-11-17 16:20:00", 3, 0.9, "2026-11-09 16:00:00"), "no other employer is touched"

    assert repair.repair(conn, apply=True, now=now) == {
        "nvidia": {"reopened": 0, "relist_reset": 0}, "state-street-hk": {"reopened": 0, "relist_reset": 0}}
    conn.close()


def test_the_repair_resets_relists_rooted_in_the_old_board_once(tmp_path):
    """ClickHouse and three others moved boards on 2026-10-29, before anything recorded the
    day. The repair resets the relists counted against the old board, records the day, and
    never runs for that employer again: a real re-post on the new board must stand."""
    repair = _load_repair()
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE companies (id TEXT PRIMARY KEY, board_since TEXT)")
    conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, company_id TEXT, delisted_at TEXT, relist_count INT, "
                 "ghost_score REAL, posted_at TEXT, first_seen_at TEXT, verified_at TEXT)")
    conn.executemany("INSERT INTO companies VALUES (?,?)", [("wayve", None), ("mongodb", None), ("amplitude", "2026-10-29 00:00:00.000000")])
    rows = [
        # the old board's own relist, counted while that board was read: stands
        ("wayve:8781849002", "wayve", "2026-11-02 16:00:00", 1, 0.9, "2026-09-03 00:00:00", "2026-07-27 05:00:00", "2026-09-28 16:00:00"),
        # the new board's row, counted against an old-board sibling: reset
        ("wayve:102a31c7", "wayve", None, 1, 0.9, "2026-10-02 00:00:00", "2026-09-19 05:00:00", "2026-12-07 16:33:20"),
        # a re-post on the new board itself: stands
        ("wayve:5f1c", "wayve", None, 1, 0.9, "2026-11-20 00:00:00", "2026-11-09 16:00:00", "2026-12-07 16:33:20"),
        ("mongodb:1", "mongodb", None, 2, 0.9, None, "2026-07-10 00:00:00", "2026-12-07 16:33:20"),
        # an employer whose day is already recorded is not looked at again
        ("amplitude:fcd8", "amplitude", None, 1, 0.9, "2026-10-28 00:00:00", "2026-07-10 00:00:00", "2026-12-07 16:33:20"),
    ]
    conn.executemany("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    now = dt.datetime(2026, 12, 8, tzinfo=UTC)

    report = repair.repair_moves(conn, apply=False, now=now)
    assert report["wayve"] == {"relist_reset": 1, "board_since_set": 1}
    assert report["amplitude"] == {"relist_reset": 0, "board_since_set": 0}
    assert report["clickhouse"] == {"relist_reset": 0, "board_since_set": 0}, "an employer not in this file"
    assert conn.execute("SELECT board_since FROM companies WHERE id='wayve'").fetchone()[0] is None, "report only"

    repair.repair_moves(conn, apply=True, now=now)
    got = {r[0]: r[1:] for r in conn.execute("SELECT id, relist_count, ghost_score, first_seen_at FROM jobs")}
    assert got["wayve:102a31c7"][0] == 0 and got["wayve:102a31c7"][1] < 0.9
    assert got["wayve:102a31c7"][2] == "2026-09-19 05:00:00", "first-seen is left as stored"
    assert got["wayve:8781849002"][0] == 1 and got["wayve:5f1c"][0] == 1
    assert got["mongodb:1"][0] == 2 and got["amplitude:fcd8"][0] == 1
    assert conn.execute("SELECT board_since FROM companies WHERE id='wayve'").fetchone()[0] == "2026-10-29 00:00:00.000000"
    assert conn.execute("SELECT board_since FROM companies WHERE id='mongodb'").fetchone()[0] is None

    # Later a posting that inherited an old first-seen date is really re-posted on the new
    # board. The repair has run for this employer; it does not touch the new count.
    conn.execute("INSERT INTO jobs VALUES ('wayve:9a2b','wayve',NULL,1,0.9,NULL,'2026-09-19 05:00:00','2026-12-14 16:00:00')")
    again = repair.repair_moves(conn, apply=True, now=now)
    assert again["wayve"] == {"relist_reset": 0, "board_since_set": 0}
    assert conn.execute("SELECT relist_count FROM jobs WHERE id='wayve:9a2b'").fetchone()[0] == 1
    conn.close()


def test_the_repair_of_moves_does_nothing_on_an_index_without_the_column(tmp_path):
    repair = _load_repair()
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE companies (id TEXT PRIMARY KEY)")
    conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, company_id TEXT, delisted_at TEXT, relist_count INT, "
                 "ghost_score REAL, posted_at TEXT, first_seen_at TEXT, verified_at TEXT)")
    conn.execute("INSERT INTO companies VALUES ('wayve')")
    conn.execute("INSERT INTO jobs VALUES ('wayve:1','wayve',NULL,1,0.9,NULL,'2026-07-27 05:00:00','2026-12-07 16:33:20')")
    assert repair.repair_moves(conn, apply=True)["wayve"] == {"relist_reset": 0, "board_since_set": 0}
    assert conn.execute("SELECT relist_count FROM jobs").fetchone()[0] == 1
    conn.close()


def test_the_weekly_workflow_repairs_before_it_reads_and_keeps_its_threshold():
    wf = (ROOT / ".github" / "workflows" / "refresh-snapshot.yml").read_text(encoding="utf-8")
    assert wf.index("run: ohp seed") < wf.index("scripts/undo_partial_delists.py") < wf.index("ohp ingest --all --fail-over 10")
