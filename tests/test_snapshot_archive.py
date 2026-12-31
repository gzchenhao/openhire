"""Two files come out of one build (0.9.10, reports/171).

The ARCHIVE is the whole public index. The public SNAPSHOT is the archive without the text of
postings the employer took down more than 30 days before: closed postings' text was 42% of the
file every client downloads, grew by about 10 MB a month without end, and no search reads it.
The row of such a posting stays, because repost detection, hiring trends and "is the posting I
applied to still up" all read it.

What has to hold, and is pinned here:

  * nothing but that text differs between the two files, not a row, not their order;
  * a row whose text was left out says so itself, so it is never read as a posting that
    stated nothing, and never mistaken for one the employer wrote no description for;
  * the snapshot is made from the archive and never the other way round;
  * if the employer's system returns such a posting again, its text comes back;
  * a weekly run asks each employer's board for its list once, not three times.
"""

from __future__ import annotations

import datetime as dt
import gzip
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from openhire import cards, config, service
from openhire.ats.base import FetchResult, JobRecord
from openhire.db.models import Application, Base, Company, Job, Watch
from openhire.pipeline import seed_runner, text_rules
from openhire.pipeline.extract import HeuristicExtractor
from openhire.pipeline.hashing import TEXT_NOT_KEPT, content_hash
from openhire.pipeline.ingest import IngestStats, ingest_company
from openhire.pipeline.snapshot import (
    TEXT_KEPT_DAYS,
    SnapshotError,
    build_snapshot,
    install_snapshot,
    trimmed_rows,
)
from openhire.seed import Candidate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import published_pair_check  # noqa: E402

UTC = dt.timezone.utc
# The newest verification in the index. Far from today's date on purpose: the 30 days are
# counted back from here, not from the clock of the machine that builds.
NEWEST = dt.datetime(2026, 7, 12, 9, 0, tzinfo=UTC)
TEXT = "Build perception models for warehouse robots. 5+ years of experience. Bachelor's degree required. " * 6


def _days_before(n: float) -> dt.datetime:
    return NEWEST - dt.timedelta(days=n)


def _job(jid, *, closed=None, text=TEXT, verified=None, title=None, company="acme", **kw) -> Job:
    title = title or f"Perception Engineer {jid}"
    return Job(
        id=f"{company}:{jid}", company_id=company, title=title, description_raw=text,
        skills=["perception", "python"], remote_policy="onsite", location="Shanghai",
        salary_min=150_000, salary_max=210_000, salary_currency="USD",
        first_seen_at=_days_before(300), posted_at=_days_before(300),
        verified_at=verified or (closed if closed is not None else NEWEST), delisted_at=closed,
        source="ats_public_api", ghost_score=0.0, role_family="engineering", relist_count=0,
        apply_channel=f"https://boards.greenhouse.io/embed/job_app?for={company}&token={jid}",
        content_hash=content_hash(title, text or ""), extraction_source="deepseek", **kw,
    )


# What the source holds, and whether the snapshot must carry the text of each.
ROWS = {
    "live": dict(),
    "closed-10d": dict(closed=_days_before(10)),
    "closed-29d": dict(closed=_days_before(29)),
    "closed-31d": dict(closed=_days_before(31)),
    "closed-200d": dict(closed=_days_before(200)),
    "closed-90d-no-text": dict(closed=_days_before(90), text=None),
    "closed-90d-empty-text": dict(closed=_days_before(90), text=""),
    "unseen-45d": dict(verified=_days_before(45)),       # not closed, only not returned lately
}
TEXT_LEFT_OUT = {"acme:closed-31d", "acme:closed-200d"}


def _source(path: Path, *, user_state: bool = False) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        s.add(Company(id="acme", name="Acme Robotics", ats_vendor="greenhouse", ats_tenant="acme",
                      careers_url="x", last_crawled_at=NEWEST))
        # Not in id order, and with a row removed in between: the files must follow the
        # order the table holds, not the key.
        s.add(_job("zz-first"))
        s.add(_job("to-delete"))
        s.flush()
        for jid, kw in ROWS.items():
            job = _job(jid, **kw)
            text_rules.stamp(job)
            s.add(job)
            s.flush()
        s.delete(s.get(Job, "acme:to-delete"))
        if user_state:
            s.add(Watch(watch_id="w_1", fingerprint="#a3f9", filters={"skills": ["rust"]},
                        created_at=NEWEST, active=True))
            s.add(Application(receipt_id="r_1", job_id="acme:live", fingerprint="#a3f9",
                              authorized=True, delivered_via="employer_site", created_at=NEWEST))
            s.add(Company(id="mine", name="My Own", ats_vendor="greenhouse", ats_tenant="mine",
                          careers_url="x", user_added=True))
            s.add(_job("1", company="mine"))
        s.commit()
    engine.dispose()


def _unpack(gz: Path, to: Path) -> Path:
    with gzip.open(gz, "rb") as f_in, open(to, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    return to


@pytest.fixture()
def pair(tmp_path):
    """(source db, snapshot db, archive db, build result)."""
    src = tmp_path / "source.db"
    _source(src)
    res = build_snapshot(str(src), str(tmp_path / "openhire-index.db.gz"), str(tmp_path / "openhire-archive.db.gz"))
    return (src, _unpack(tmp_path / "openhire-index.db.gz", tmp_path / "snapshot.db"),
            _unpack(tmp_path / "openhire-archive.db.gz", tmp_path / "archive.db"), res)


def _rows(db: Path, columns: str = "*") -> list[tuple]:
    con = sqlite3.connect(db)
    try:
        return con.execute(f"SELECT {columns} FROM jobs ORDER BY rowid").fetchall()
    finally:
        con.close()


def _texts(db: Path) -> dict[str, tuple]:
    return {r[0]: (r[1], r[2]) for r in _rows(db, "id, description_raw, content_hash")}


# --- the two files -----------------------------------------------------------------------

def test_the_snapshot_leaves_out_old_closed_text_and_the_archive_leaves_out_nothing(pair):
    src, snapshot, archive, res = pair
    was = _texts(src)
    assert _texts(archive) == was, "the archive is the source, text and all"
    got = _texts(snapshot)
    assert {jid for jid, (_, h) in got.items() if h == TEXT_NOT_KEPT} == TEXT_LEFT_OUT
    for jid in TEXT_LEFT_OUT:
        assert got[jid] == (None, TEXT_NOT_KEPT)
    for jid in set(got) - TEXT_LEFT_OUT:
        assert got[jid] == was[jid], f"{jid} must be carried as it is"
    assert res.text_dropped == len(TEXT_LEFT_OUT) and TEXT_KEPT_DAYS == 30
    assert res.archive_path is not None and res.archive_gz_bytes and res.gz_bytes


def test_nothing_but_the_text_differs_and_the_order_is_the_tables(pair):
    src, snapshot, archive, _ = pair
    columns = [r[1] for r in sqlite3.connect(src).execute("PRAGMA table_info(jobs)")]
    rest = ", ".join(c for c in columns if c not in ("description_raw", "content_hash"))
    assert _rows(snapshot, rest) == _rows(archive, rest) == _rows(src, rest)
    order = [r[0] for r in _rows(src, "id")]
    assert order[0] == "acme:zz-first" and order != sorted(order), "the fixture is not in key order"
    assert [r[0] for r in _rows(snapshot, "id")] == [r[0] for r in _rows(archive, "id")] == order
    # What a search reads of a live posting is the same bytes in both.
    live = "id, title, description_raw, skills, text_rules, text_rules_v, content_hash"
    con = sqlite3.connect(snapshot)
    con.execute("ATTACH DATABASE ? AS arch", (str(archive),))
    assert con.execute(
        f"SELECT count(*) FROM (SELECT {live} FROM arch.jobs WHERE delisted_at IS NULL "
        f"EXCEPT SELECT {live} FROM main.jobs WHERE delisted_at IS NULL)").fetchone()[0] == 0
    con.close()


def test_the_thirty_days_are_counted_from_the_newest_verification_not_from_today(pair):
    """Built today, every closed posting in the fixture is hundreds of days old by the
    clock. Measured from the index's own newest verification, two of them are inside the
    window, and they keep their text."""
    _, snapshot, _, _ = pair
    got = _texts(snapshot)
    assert (dt.datetime.now(UTC) - NEWEST).days > 60
    for jid in ("acme:closed-10d", "acme:closed-29d"):
        assert got[jid][0] == TEXT and got[jid][1] != TEXT_NOT_KEPT


def test_a_posting_the_employer_gave_no_text_for_is_not_marked(pair):
    """It lost nothing, so it must not say that it did: get_job tells the two cases apart."""
    _, snapshot, _, _ = pair
    got = _texts(snapshot)
    assert got["acme:closed-90d-no-text"][0] is None and got["acme:closed-90d-no-text"][1] != TEXT_NOT_KEPT
    assert got["acme:closed-90d-empty-text"][0] == "" and got["acme:closed-90d-empty-text"][1] != TEXT_NOT_KEPT


def test_a_posting_not_returned_lately_but_never_closed_keeps_its_text(pair):
    _, snapshot, _, _ = pair
    assert _texts(snapshot)["acme:unseen-45d"][0] == TEXT


def test_every_text_can_be_kept_when_asked(tmp_path):
    src = tmp_path / "source.db"
    _source(src)
    res = build_snapshot(str(src), str(tmp_path / "all.db.gz"), text_kept_days=None)
    assert res.text_dropped == 0
    assert _texts(_unpack(tmp_path / "all.db.gz", tmp_path / "all.db")) == _texts(src)


def test_user_state_reaches_neither_file(tmp_path):
    src = tmp_path / "source.db"
    _source(src, user_state=True)
    build_snapshot(str(src), str(tmp_path / "i.db.gz"), str(tmp_path / "a.db.gz"))
    for name in ("i", "a"):
        db = _unpack(tmp_path / f"{name}.db.gz", tmp_path / f"{name}.db")
        con = sqlite3.connect(db)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {"companies", "jobs"}, tables
        assert con.execute("SELECT count(*) FROM companies WHERE id = 'mine'").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM jobs WHERE company_id = 'mine'").fetchone()[0] == 0
        con.close()


# --- the snapshot is made from the archive, never the other way round --------------------

def test_an_index_installed_from_the_snapshot_cannot_be_built_from(pair, tmp_path):
    """Built into an archive it would pass a file with holes off as the full history, and the
    weekly run would start from it."""
    _, snapshot, _, _ = pair
    assert trimmed_rows(sqlite3.connect(snapshot)) == len(TEXT_LEFT_OUT)
    out, arch = tmp_path / "again.db.gz", tmp_path / "again-archive.db.gz"
    with pytest.raises(SnapshotError) as err:
        build_snapshot(str(snapshot), str(out), str(arch))
    assert "archive" in str(err.value) and "2 postings" in str(err.value)
    assert not out.exists() and not arch.exists(), "nothing may be written"
    with pytest.raises(SnapshotError):
        build_snapshot(str(snapshot), str(out))     # nor the snapshot alone


def test_an_index_installed_from_the_archive_builds_the_same_pair_again(pair, tmp_path):
    _, snapshot, archive, _ = pair
    user_db = tmp_path / "user.db"
    install_snapshot(str(tmp_path / "openhire-archive.db.gz"), str(user_db))
    build_snapshot(str(user_db), str(tmp_path / "i2.db.gz"), str(tmp_path / "a2.db.gz"))
    assert _rows(_unpack(tmp_path / "i2.db.gz", tmp_path / "i2.db")) == _rows(snapshot)
    assert _rows(_unpack(tmp_path / "a2.db.gz", tmp_path / "a2.db")) == _rows(archive)


def test_the_pair_check_passes_the_pair_and_catches_what_would_be_wrong(pair, tmp_path):
    _, snapshot, archive, _ = pair
    facts, problems = published_pair_check.check_pair(snapshot, archive)
    assert problems == [] and facts["text_left_out"] == len(TEXT_LEFT_OUT) and facts["rows"] == len(ROWS) + 1

    def broken(name: str, source: Path, sql: str) -> Path:
        db = tmp_path / name
        shutil.copyfile(source, db)
        con = sqlite3.connect(db)
        con.execute(sql)
        con.commit()
        con.close()
        return db

    def wrong(snap: Path, arch: Path) -> str:
        return " | ".join(published_pair_check.check_pair(snap, arch)[1])

    assert "not the full history" in wrong(archive, snapshot), "the two files swapped"
    assert "lost their text without being closed for more than 30 days" in wrong(
        broken("s1.db", snapshot, f"UPDATE jobs SET description_raw = NULL, content_hash = '{TEXT_NOT_KEPT}' WHERE id = 'acme:live'"), archive)
    assert "still carry their text" in wrong(
        broken("s2.db", archive, "UPDATE jobs SET title = title"), archive), "a snapshot nobody trimmed"
    assert "do not carry the archive's text" in wrong(
        broken("s3.db", snapshot, "UPDATE jobs SET description_raw = 'edited' WHERE id = 'acme:live'"), archive)
    assert "outside the description" in wrong(
        broken("s4.db", snapshot, "UPDATE jobs SET salary_max = 999 WHERE id = 'acme:closed-200d'"), archive)
    assert "differ" in wrong(broken("s5.db", snapshot, "DELETE FROM jobs WHERE id = 'acme:closed-10d'"), archive)
    assert "marked as held without text and still carry one" in wrong(
        broken("s6.db", snapshot, "UPDATE jobs SET description_raw = 'x' WHERE id = 'acme:closed-200d'"), archive)


# --- what a reader is told ----------------------------------------------------------------

@pytest.fixture()
def from_snapshot(pair):
    _, snapshot, _, _ = pair
    engine = create_engine(f"sqlite+pysqlite:///{snapshot.as_posix()}", future=True)
    Base.metadata.create_all(engine)       # the user-state tables a client adds on opening
    with Session(engine, future=True) as s:
        yield s
    engine.dispose()


def test_get_job_says_the_text_is_not_kept_and_does_not_say_the_posting_was_silent(from_snapshot):
    out = service.get_job(from_snapshot, "acme:closed-200d", now=NEWEST)
    assert out["status"] == "closed" and out["description"] == "" and out["description_total_chars"] == 0
    note = out["text_not_kept"]
    assert note["kept_days"] == 30 and note["closed_on"] == _days_before(200).date().isoformat()
    assert note["archive_url"] == config.ARCHIVE_URL and config.ARCHIVE_URL.endswith("/openhire-archive.db.gz")
    assert "不是启事没写" in note["zh"] and "not because the posting was silent" in note["en"]
    assert note["en"] in out["description_note"] and "gave no description" not in out["description_note"]
    assert [c["code"] for c in out["check_before_apply"]] == ["posting_text_not_kept"]
    # What was read while the text was there is still on the row.
    assert out["skills"] == ["perception", "python"] and out["salary_max"] == 210_000 and out["title"]


def test_a_closed_posting_inside_the_window_reads_as_before(from_snapshot):
    out = service.get_job(from_snapshot, "acme:closed-10d", now=NEWEST)
    assert out["status"] == "closed" and out["description"] == TEXT and "text_not_kept" not in out
    assert out["requirements"]["min_years"] == 5 and out["requirements"]["min_degree"] == "bachelor"
    assert "posting_text_not_kept" not in [c["code"] for c in out["check_before_apply"]]


def test_a_posting_the_employer_wrote_nothing_for_still_says_that(from_snapshot):
    out = service.get_job(from_snapshot, "acme:closed-90d-no-text", now=NEWEST)
    assert "text_not_kept" not in out and "gave no description" in out["description_note"]


def test_the_posting_card_does_not_print_not_stated_for_a_text_it_does_not_hold(from_snapshot):
    check = cards.check_posting(from_snapshot, "acme:closed-200d", now=NEWEST)
    assert check["text_not_kept"]["kept_days"] == 30
    for lang, never in (("zh", ("最低学历：", "最少年限：")), ("en", ("Lowest required degree:", "Fewest years asked:"))):
        card = check["card"][lang]
        assert check["text_not_kept"][lang] in card, lang
        assert not any(line in card for line in never), f"{lang}: a line about a text nobody here has read"
    kept = cards.check_posting(from_snapshot, "acme:closed-10d", now=NEWEST)
    assert "text_not_kept" not in kept and "最少年限：5 年" in kept["card"]["zh"]


def test_a_closed_posting_was_open_until_it_closed_not_until_today(from_snapshot):
    """Posted 300 days before, taken down 200 days before: it was up for 100 days. Counted to
    today it read "open 300 days" beside "closed"."""
    out = service.get_job(from_snapshot, "acme:closed-200d", now=NEWEST)
    assert out["days_open"] == 100
    zh, en = out["dates_in_words"]["zh"], out["dates_in_words"]["en"]
    assert "相隔 100 天" in zh and "100 days from that date" in en
    live = service.get_job(from_snapshot, "acme:live", now=NEWEST)
    assert live["days_open"] == 300, "a live posting is counted to today, as before"


def test_a_closed_posting_is_not_followed_by_advice_to_confirm_it_is_still_being_filled(from_snapshot):
    """Up 290 days, then taken down. "Confirm it is still being filled before applying" under
    "closed" is advice about a posting nobody can apply to; on a live one it stays."""
    closed = service.get_job(from_snapshot, "acme:closed-10d", now=NEWEST)
    assert closed["status"] == "closed" and closed["days_open"] == 290
    assert "open_over_90d" not in [c["code"] for c in closed["check_before_apply"]]
    live = service.get_job(from_snapshot, "acme:live", now=NEWEST)
    assert "open_over_90d" in [c["code"] for c in live["check_before_apply"]]


def test_a_search_answers_the_same_from_either_file(pair):
    """A search reads live postings, and the two files hold the same live postings."""
    _, snapshot, archive, _ = pair
    answers = []
    for db in (snapshot, archive):
        engine = create_engine(f"sqlite+pysqlite:///{db.as_posix()}", future=True)
        Base.metadata.create_all(engine)
        with Session(engine, future=True) as s:
            answers.append([
                service.search_jobs(s, skills=["perception"], now=NEWEST),
                service.search_jobs(s, entry_level=True, now=NEWEST),
                service.search_jobs(s, title=["engineer"], location="shanghai", now=NEWEST),
                service.get_company_info(s, "acme", now=NEWEST),
            ])
        engine.dispose()
    assert answers[0] == answers[1] and answers[0][0], "and the search found something"


# --- the same posting comes back ---------------------------------------------------------

def _read(session, records, when) -> IngestStats:
    stats = IngestStats()
    ingest_company(session, session.get(Company, "acme"),
                   FetchResult(ok=True, status=200, records=records), HeuristicExtractor(), stats, now=when)
    session.flush()
    return stats


def _record(jid: str, title: str, text: str = TEXT) -> JobRecord:
    return JobRecord(ats_job_id=jid, title=title, description_raw=text, location="Shanghai", remote_hint=None,
                     apply_channel=f"https://boards.greenhouse.io/embed/job_app?for=acme&token={jid}")


def test_a_posting_whose_text_was_left_out_gets_it_back_when_the_board_returns_it(from_snapshot):
    """The marker equals no hash a reader computes, so the row is not taken for unchanged
    and left live with no text (which every release before this one would have done had the
    hash been kept)."""
    s = from_snapshot
    later = NEWEST + dt.timedelta(days=7)
    live_ids = [j.id.split(":", 1)[1] for j in s.execute(select(Job).where(Job.delisted_at.is_(None))).scalars()]
    records = [_record(i, s.get(Job, f"acme:{i}").title, s.get(Job, f"acme:{i}").description_raw or "") for i in live_ids]
    _read(s, records + [_record("closed-200d", "Perception Engineer closed-200d")], later)
    job = s.get(Job, "acme:closed-200d")
    assert job.delisted_at is None and job.description_raw == TEXT
    assert job.content_hash == content_hash(job.title, TEXT) != TEXT_NOT_KEPT
    assert text_rules.cached(job.text_rules_v, job.text_rules)["h"] == text_rules.text_digest(job.title, TEXT)
    assert job.extraction_source == "heuristic", "the tags were read again, by the reader that was there"
    out = service.get_job(s, "acme:closed-200d", now=later)
    assert out["status"] == "live" and "text_not_kept" not in out and out["requirements"]["min_years"] == 5


def test_a_repost_is_still_recognised_against_a_posting_whose_text_was_left_out(from_snapshot):
    """Repost detection reads the closed sibling's title and dates, never its text."""
    s = from_snapshot
    later = NEWEST + dt.timedelta(days=7)
    stats = _read(s, [_record("brand-new-id", "Perception Engineer closed-200d")], later)
    new = s.get(Job, "acme:brand-new-id")
    assert stats.jobs_relisted == 1 and new.relist_count == 1
    assert service._aware(new.first_seen_at) == _days_before(300)
    assert s.get(Job, "acme:closed-200d").content_hash == TEXT_NOT_KEPT, "the old row is left as it is"


# --- one read per employer per run -------------------------------------------------------

def _recording_fetch(calls: list):
    async def fetch_all(refs, on_result=None, probe=False):
        calls.append(sorted(r.id for r in refs))
        return {r.id: FetchResult(ok=True, status=200, records=[_record("1", "t")]) for r in refs}
    return fetch_all


@pytest.fixture()
def roster(monkeypatch):
    from openhire.db import init_db, session_scope

    init_db()
    with session_scope() as s:
        for table in (Job, Company):
            for row in s.execute(select(table)).scalars():
                s.delete(row)
        s.flush()
        s.add(Company(id="stays", name="Old Name", ats_vendor="greenhouse", ats_tenant="stays",
                      careers_url="old", last_crawled_at=NEWEST))
        s.add(Company(id="moved", name="Moved", ats_vendor="greenhouse", ats_tenant="moved",
                      careers_url="x", last_crawled_at=NEWEST))
    candidates = [
        Candidate(vendor="greenhouse", tenant="stays", name="New Name"),
        Candidate(vendor="ashby", tenant="moved-inc", name="Moved", company_id="moved"),
        Candidate(vendor="ashby", tenant="newcomer", name="Newcomer"),
    ]
    calls: list = []
    monkeypatch.setattr(seed_runner, "all_candidates", lambda: candidates)
    monkeypatch.setattr(seed_runner, "fetch_all", _recording_fetch(calls))
    return calls


def test_the_roster_step_reads_only_an_employer_that_is_new_or_has_moved(roster):
    """Until 0.9.10 it read every board, and the crawl that follows read every board again."""
    from openhire.db import session_scope

    stats = seed_runner.seed_companies()
    assert roster == [["moved", "newcomer"]], "the employer already here on the same board is not asked"
    assert (stats.verified, stats.inserted, stats.not_read, stats.rejected) == (2, 1, 1, 0)
    with session_scope() as s:
        stays = s.get(Company, "stays")
        assert stays.name == "New Name" and stays.careers_url != "old", "a corrected name lands without a read"
        assert stays.last_crawled_at is not None
        moved = s.get(Company, "moved")
        assert (moved.ats_vendor, moved.ats_tenant) == ("ashby", "moved-inc")
        assert moved.last_crawled_at is None and moved.board_since is not None
        assert s.get(Company, "newcomer") is not None

    roster.clear()
    again = seed_runner.seed_companies()
    assert roster == [] and again.not_read == 3, "a second run in the same week reads nobody"


def test_every_board_can_still_be_read_when_asked(roster):
    stats = seed_runner.seed_companies(revalidate=True)
    assert roster == [["moved", "newcomer", "stays"]] and stats.verified == 3 and stats.not_read == 0


def test_a_first_run_downloads_and_reads_no_board(pair, tmp_path, monkeypatch):
    """`ohp bootstrap` went on to read every employer's board from the user's machine: 20
    minutes and more for data the weekly rebuild had read days earlier."""
    from typer.testing import CliRunner

    import openhire.pipeline as pipeline
    from openhire import cli
    from openhire.db.session import dispose_engine

    crawls: list = []
    monkeypatch.setattr(pipeline, "run_ingest", lambda **kw: crawls.append(kw) or IngestStats())
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite+pysqlite:///{(tmp_path / 'first.db').as_posix()}")
    dispose_engine()
    try:
        gz = tmp_path / "openhire-index.db.gz"
        res = CliRunner().invoke(cli.app, ["bootstrap", "--yes", "--snapshot-url", str(gz)])
        assert res.exit_code == 0, res.output
        assert crawls == [] and "快照就绪" in res.output and "增量刷新" not in res.output
        assert "ohp refresh" in res.output
        con = sqlite3.connect(tmp_path / "first.db")
        assert con.execute("SELECT count(*) FROM jobs").fetchone()[0] == len(ROWS) + 1
        con.close()

        res = CliRunner().invoke(cli.app, ["bootstrap", "--yes", "--force", "--refresh", "--snapshot-url", str(gz)])
        assert res.exit_code == 0, res.output
        assert len(crawls) == 1 and "增量刷新" in res.output, "asked for, the full read still happens"
    finally:
        dispose_engine()


def test_the_build_command_writes_both_files(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from openhire import cli
    from openhire.db.session import dispose_engine

    src = tmp_path / "source.db"
    _source(src)
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite+pysqlite:///{src.as_posix()}")
    dispose_engine()
    try:
        out = tmp_path / "dist" / "openhire-index.db.gz"
        res = CliRunner().invoke(cli.app, ["snapshot-build", "--out", str(out)])
        assert res.exit_code == 0, res.output
        assert out.exists() and (tmp_path / "dist" / "openhire-archive.db.gz").exists()
        assert "先传归档" in res.output
        _, problems = published_pair_check.check_pair(
            _unpack(out, tmp_path / "i.db"), _unpack(tmp_path / "dist" / "openhire-archive.db.gz", tmp_path / "a.db"))
        assert problems == []
    finally:
        dispose_engine()


def _weekly() -> tuple[str, list[dict]]:
    import yaml

    text = (ROOT / ".github" / "workflows" / "refresh-snapshot.yml").read_text(encoding="utf-8")
    return text, yaml.safe_load(text)["jobs"]["refresh"]["steps"]


def test_the_weekly_run_starts_from_the_archive_and_publishes_the_archive_first():
    text, steps = _weekly()
    names = [s.get("name", "") for s in steps]
    start = steps[names.index("Start from the archive")]["run"]
    assert '"$ARCHIVE_ASSET"' in start and "trimmed_rows" in start, "and refuses a starting file with holes"
    assert names.index("Start from the archive") < names.index("Re-seed company roster")
    build = steps[names.index("Build the archive and the snapshot")]["run"]
    assert '--out "dist/$SNAPSHOT_ASSET"' in build and '--archive-out "dist/$ARCHIVE_ASSET"' in build
    publish = steps[names.index("Publish both to the Release")]["run"]
    assert publish.index("dist/$ARCHIVE_ASSET") < publish.index("dist/$SNAPSHOT_ASSET"), (
        "the archive first: the next run starts from it")
    assert text.index("gh release upload") < text.index("scripts/published_pair_check.py")
    assert "openhire-archive.db.gz" in text and "openhire-index.db.gz" in text


def test_the_weekly_run_asks_each_board_once():
    """Three steps used to reach the employers' systems for whole lists: the roster check, the
    crawl, and `ohp bootstrap` playing a new user. One does now, and none of them does in a
    run that only rebuilds what is stored."""
    text, steps = _weekly()
    by_name = {s.get("name", ""): s for s in steps}
    assert by_name["Re-seed company roster"]["run"].strip() == "ohp seed", "not --revalidate"
    assert sum("ohp ingest" in (s.get("run") or "") for s in steps) == 1
    newcomer = by_name["Bootstrap as a brand-new user"]["run"]
    assert "ohp bootstrap --yes" in newcomer and "--refresh" not in newcomer and "--fresh" not in newcomer
    for name in ("Re-seed company roster", "Refresh from the public ATS"):
        assert by_name[name]["if"] == "${{ !inputs.publish_only }}", name
    reaches_out = [s.get("name") for s in steps if any(
        host in (s.get("run") or "") for host in ("zhiye.com", "lixiang.com", "mokahr", "greenhouse", "curl "))]
    assert reaches_out == [], f"only the crawl talks to an employer's system: {reaches_out}"
    assert "publish_only" in yaml_inputs(text)


def yaml_inputs(text: str) -> dict:
    import yaml

    doc = yaml.safe_load(text)
    on = doc.get("on") or doc.get(True)        # PyYAML reads the bare key `on` as True
    return on["workflow_dispatch"]["inputs"]
