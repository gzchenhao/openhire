"""A search holds one page of postings, not the live index (0.9.3).

Every search and every watch used to load each live posting, description included, into one
list before filtering. With 52,405 rows in a 355 MB index (2026-11-30) the first search after a
start took the server from 86 MB to a 466 MB peak. The hosted instance has 512 MB: its process
died in the middle of the deploy check for 0.9.2 (run 47847697992, a tool call answered 200
with an empty body, then the host answered 503).

What is pinned here: the live set is scanned in batches and nothing of it is kept but ids and
scores; the description stays on disk unless a filter decides on it; the page that goes back is
loaded whole; counting keeps no posting at all; and the order, the totals and the watch baseline
are what they were.

The rows here carry no stored text rules (0.9.4, tests/test_text_rules.py), so every filter on
the text reads the descriptions: this file is the measure of that slow path.
"""

from __future__ import annotations

import datetime as dt
import gc
import re
import tracemalloc
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from openhire import service
from openhire.db.models import Base, Company, Job

NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)
ROWS = 3000
TEXT_CHARS = 6000          # ASCII, so the index holds ROWS * TEXT_CHARS bytes of description
SRC = Path(__file__).resolve().parents[1] / "src" / "openhire"


def _job(i: int) -> Job:
    posted = NOW - dt.timedelta(days=i % 90, minutes=i)
    title = "Senior Perception Engineer" if i % 2 else "Perception Engineer"
    text = f"row {i}. We need 3+ years of experience. " + ("x" * 60 + "\n") * (TEXT_CHARS // 61)
    return Job(id=f"acme:{i}", company_id="acme", title=title, description_raw=text, skills=["python"],
               remote_policy="onsite", location="上海", first_seen_at=posted, verified_at=NOW, posted_at=posted,
               source="ats_public_api", content_hash=f"h{i}", ghost_score=0.0,
               apply_channel=f"https://job-boards.greenhouse.io/acme/jobs/{i}")


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    path = tmp_path_factory.mktemp("scan") / "index.db"
    eng = create_engine(f"sqlite+pysqlite:///{path}", future=True)
    Base.metadata.create_all(eng)
    with Session(eng, future=True) as s:
        s.add(Company(id="acme", name="Acme", ats_vendor="greenhouse", ats_tenant="acme", last_crawled_at=NOW))
        for start in range(0, ROWS, 500):
            s.add_all([_job(i) for i in range(start, min(start + 500, ROWS))])
            s.commit()
            s.expunge_all()
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    with Session(engine, future=True) as s:
        yield s


def _alive(session: Session) -> int:
    gc.collect()
    return sum(1 for o in session.identity_map.values() if isinstance(o, Job))


def _rank(db, limit, **kw):
    return service._filter_and_rank(db, None, None, None, None, limit, NOW, **kw)


def test_a_search_keeps_only_the_page_it_returns(db):
    rows = _rank(db, 5)
    assert len(rows) == 5
    assert _alive(db) == 5


def test_counting_keeps_no_posting(db):
    n, extra = service._count_matches(db, None, None, None, None, NOW,
                                      also=lambda rules: rules["min_years"] == 3)
    assert (n, extra) == (ROWS, ROWS)
    assert _alive(db) == 0


def test_the_batch_is_small():
    # The whole point: memory follows the batch, not the index.
    assert 50 <= service.SCAN_BATCH <= 500


def _statements(engine, run) -> list[str]:
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return [s for s in seen if "FROM jobs" in s and "count(" not in s.lower() and "max(" not in s.lower()]


def test_the_description_stays_on_disk_unless_a_filter_decides_on_it(db, engine):
    plain = _statements(engine, lambda: service._count_matches(db, None, None, None, None, NOW, title=["perception"]))
    assert plain and all("description_raw" not in s for s in plain), plain

    # A filter on the text rules asks for the text of the rows whose stored answer is not
    # today's, and of no other row (the CASE of service._stale_text_column).
    for needs_rules in (dict(seniority=["senior"]), dict(entry_level=True)):
        read = _statements(engine, lambda: service._count_matches(db, None, None, None, None, NOW, **needs_rules))
        assert read and all("CASE WHEN" in s and "description_raw" in s for s in read), needs_rules
    asked = _statements(engine, lambda: service._count_matches(
        db, None, None, None, None, NOW, also=lambda rules: rules["level"] == "senior"))
    assert asked and all("CASE WHEN" in s and "description_raw" in s for s in asked)

    # remote_scope reads the text itself, of remote postings only.
    scope = _statements(engine, lambda: service._count_matches(db, None, None, None, None, NOW, remote_scope="worldwide"))
    assert scope and all("description_raw" in s and "remote_policy = ?" in s for s in scope)


def test_the_page_comes_back_whole(db):
    for job, _ in _rank(db, 7, offset=20):
        assert "description_raw" not in sa_inspect(job).unloaded
        assert job.description_raw.startswith(f"row {job.id.split(':')[1]}.")


def test_a_scan_hands_back_rows_of_the_index_and_a_page_loads_the_postings(db):
    """0.9.8: what a scan yields is a row of the columns it filtered on, never a posting, so
    nothing of a posting is in memory until a page asks for it by id."""
    held = []
    for row, _ in service._scan_matches(db, None, None, None, None, NOW, title=["senior"]):
        if len(held) < 3:
            held.append(row)
    assert all(not isinstance(r, Job) for r in held) and _alive(db) == 0
    assert all({"seq", "id", "company_id", "title", "location", "posted_at"} <= set(r._fields) for r in held)
    assert all("description_raw" not in r._fields and "text" not in r._fields for r in held)
    page = {j.id: j for j, _ in _rank(db, ROWS, title=["senior"])}
    for r in held:
        assert "description_raw" not in sa_inspect(page[r.id]).unloaded
        assert page[r.id].description_raw.startswith(f"row {r.id.split(':')[1]}.")


def test_pages_add_up_to_one_order_and_the_total_is_the_whole_match(db):
    counted: dict = {}
    everything = [j.id for j, _ in _rank(db, ROWS, total_out=counted, title=["senior"])]
    assert counted == {"matched": ROWS // 2} and len(everything) == ROWS // 2
    paged: list[str] = []
    for offset in range(0, 60, 7):
        paged += [j.id for j, _ in _rank(db, 7, offset=offset, title=["senior"])]
    assert paged == everything[:len(paged)]
    scores = [s for _, s in _rank(db, 50)]
    assert scores == sorted(scores, reverse=True)


def test_a_search_with_a_filter_on_the_text_peaks_far_below_the_text_it_reads(db):
    """The measure itself: a seniority search reads every description, and still holds only a
    batch of them. Loading the live set at once held all of it (the old code peaks above the
    whole text here)."""
    whole_text = ROWS * TEXT_CHARS
    gc.collect()
    tracemalloc.start()
    try:
        counted: dict = {}
        rows = service.search_jobs(db, seniority=["senior"], limit=5, now=NOW, total_out=counted)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(rows) == 5 and counted["matched"] == ROWS // 2
    assert peak < whole_text / 2, f"peak {peak / 1e6:.1f} MB for {whole_text / 1e6:.1f} MB of descriptions"


def test_a_first_watch_pull_still_counts_everything_and_hands_over_the_next_hundred(db):
    fp = "#a1b2c3-d4e5f6-a7b8c9-d0e1f2"
    reg = service.watch_intent(db, fp, {"title": ["senior"]}, now=NOW)
    assert reg["matching_now"] == ROWS // 2
    db.commit()
    pulled = service.check_watches(db, fp, now=NOW)
    entry = pulled["results"][0]
    listed = [r["job_id"] for r in entry["baseline_postings"]]
    rest = entry["baseline_not_listed_job_ids"]
    assert entry["baseline_count"] == entry["total_matching"] == ROWS // 2
    assert len(listed) == service.WATCH_PAGE and len(rest) == 100 and not set(listed) & set(rest)
    # The same order a search gives: the page, then the hundred after it.
    order = [j.id for j, _ in _rank(db, service.WATCH_PAGE + 100, title=["senior"])]
    assert listed + rest == order
    db.rollback()


def test_no_caller_asks_the_ranker_for_everything():
    """`_filter_and_rank` loads the page it returns whole. A caller that wants a number counts
    (`_count_matches`); one that wants a total beside a page passes `total_out`."""
    for name in ("service.py", "dashboard.py", "mcp_server.py", "cards.py", "cli.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        for call in re.finditer(r"_filter_and_rank\((?:[^()]|\([^()]*\))*\)", text):
            assert not re.search(r"100_000|10\s*\*\*\s*9|1_000_000", call.group(0)), (name, call.group(0)[:160])
