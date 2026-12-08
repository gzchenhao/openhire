"""A list that stopped part-way is not the whole board (0.9.6, reports/166).

What happened: Workday answered 429 after the first pages of NVIDIA's list on three weekly
reads (2026-11-17, 11-30, 12-07). The reader kept the pages it had ("a partial roster still
beats none") and returned them as an ordinary success, and ingest marked every posting it had
not reached as closed: 1,919, then 220, then 20. Five paginated readers shared the pattern.

What these pin: each reader says when its list is not whole; ingest stores what was read and
delists nothing on the strength of what was not; a watched board reports nothing closed and
forgets nothing; read_board and refresh_index say so in their results.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from openhire import service
from openhire.ats import beisen, lixiang, moka, smartrecruiters, workday
from openhire.ats.base import FetchResult, JobRecord
from openhire.ats.beisen import BeisenClient
from openhire.ats.lixiang import LixiangClient
from openhire.ats.moka import MokaClient
from openhire.ats.smartrecruiters import SmartRecruitersClient
from openhire.ats.workday import WorkdayClient
from openhire.db.models import Base, Company, Job
from openhire.pipeline.extract import HeuristicExtractor
from openhire.pipeline.ingest import IngestStats, ingest_company

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 1, tzinfo=UTC)


# --- the result type ----------------------------------------------------------
def test_a_fetch_result_is_whole_unless_a_reader_says_otherwise():
    assert FetchResult(ok=True, status=200).complete is True
    assert FetchResult(ok=True, status=200).incomplete_reason is None


# --- Workday ------------------------------------------------------------------
class _Resp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload, headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _Workday:
    """A board of `total` postings whose list refuses every request from page `refuse_from`
    on, or serves only the first `cap` postings however many it says it has."""

    def __init__(self, total, refuse_from=None, cap=None):
        self.cookies, self.total, self.refuse_from, self.cap = {}, total, refuse_from, cap
        self.posts = 0

    async def get(self, url, headers=None, **kw):
        if "/wday/cxs/" not in url:
            return _Resp(200)
        n = url.rsplit("_JR", 1)[-1]
        return _Resp(200, {"jobPostingInfo": {"title": f"E{n}", "jobReqId": f"JR{n}", "location": "Santa Clara"}})

    async def post(self, url, json=None, headers=None, **kw):
        self.posts += 1
        page = json["offset"] // 20
        if self.refuse_from is not None and page >= self.refuse_from:
            return _Resp(429)
        last = min(json["offset"] + 20, self.total if self.cap is None else min(self.total, self.cap))
        rows = [{"title": f"E{i}", "externalPath": f"/job/US/E_JR{i}", "locationsText": "Santa Clara",
                 "bulletFields": [f"JR{i}"]} for i in range(json["offset"] + 1, last + 1)]
        return _Resp(200, {"total": self.total if page == 0 else 0, "jobPostings": rows})


@pytest.fixture()
def no_waits(monkeypatch):
    async def none(_seconds):
        return None
    monkeypatch.setattr(workday, "_pause", none)


def test_workday_refused_after_the_first_pages_is_a_partial_read(no_waits):
    fake = _Workday(total=100, refuse_from=2)
    res = asyncio.run(WorkdayClient().fetch(fake, "nvidia.wd5/NVIDIAExternalCareerSite"))
    assert res.ok and res.count == 40, "what was read is kept"
    assert res.complete is False and "429" in res.incomplete_reason and "40" in res.incomplete_reason


def test_workday_whole_list_is_whole(no_waits):
    res = asyncio.run(WorkdayClient().fetch(_Workday(total=45), "nvidia.wd5/NVIDIAExternalCareerSite"))
    assert res.ok and res.count == 45 and res.complete is True and res.incomplete_reason is None


def test_workday_list_the_board_caps_is_a_partial_read(no_waits):
    """Workday serves 2,000 postings of a larger board. Which ones fall outside the cap moves
    from read to read, so their absence says nothing either."""
    res = asyncio.run(WorkdayClient().fetch(_Workday(total=100, cap=45), "nvidia.wd5/NVIDIAExternalCareerSite"))
    assert res.ok and res.count == 45
    assert res.complete is False and "45 of 100" in res.incomplete_reason


def test_workday_a_posting_or_two_closing_during_the_read_is_still_a_whole_list(no_waits):
    res = asyncio.run(WorkdayClient().fetch(_Workday(total=47, cap=45), "nvidia.wd5/NVIDIAExternalCareerSite"))
    assert res.ok and res.complete is True, "short by less than a page is churn, not a cap"


def test_workday_seed_probe_reads_one_page_and_makes_no_claim_about_the_rest(no_waits):
    res = asyncio.run(WorkdayClient().probe(_Workday(total=100), "nvidia.wd5/NVIDIAExternalCareerSite"))
    assert res.ok and res.count == 20 and res.complete is True


def test_workday_refused_on_the_first_page_is_still_a_failure(no_waits):
    res = asyncio.run(WorkdayClient().fetch(_Workday(total=100, refuse_from=0), "nvidia.wd5/NVIDIAExternalCareerSite"))
    assert res.ok is False and res.status == 429


# --- SmartRecruiters ----------------------------------------------------------
def _sr_page(start, n, total):
    return {"totalFound": total, "content": [
        {"id": str(i), "name": f"Engineer {i}", "location": {"city": "Stuttgart", "country": "de"}}
        for i in range(start, start + n)]}


def _sr(refuse_second_page: bool):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/postings"):
            if request.url.params.get("offset") == "0":
                return httpx.Response(200, json=_sr_page(0, 100, 150))
            return httpx.Response(429 if refuse_second_page else 200, json=_sr_page(100, 50, 150))
        return httpx.Response(200, json={"jobAd": {"sections": {}}})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await SmartRecruitersClient().fetch(client, "BoschGroup")
    return asyncio.run(go())


def test_smartrecruiters_refused_on_a_later_page_is_a_partial_read():
    res = _sr(refuse_second_page=True)
    assert res.ok and res.count == 100 and res.complete is False and "429" in res.incomplete_reason
    whole = _sr(refuse_second_page=False)
    assert whole.ok and whole.count == 150 and whole.complete is True


# --- Beisen -------------------------------------------------------------------
def _beisen(fail_second_page: bool):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        page = body.get("PageIndex", body.get("pageIndex", 0))
        calls.append(page)
        if len(calls) == 1:
            rows = [{"Id": i, "JobAdName": f"工程师{i}", "PostDate": "2026-11-20"} for i in range(1, beisen._PAGE_SIZE + 1)]
            return httpx.Response(200, json={"Count": beisen._PAGE_SIZE + 5, "Data": rows})
        if fail_second_page:
            return httpx.Response(503, text="busy")
        rows = [{"Id": 1000 + i, "JobAdName": f"工程师{1000 + i}", "PostDate": "2026-11-20"} for i in range(5)]
        return httpx.Response(200, json={"Count": beisen._PAGE_SIZE + 5, "Data": rows})

    calls: list = []

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await BeisenClient().fetch(client, "unitree")
    return asyncio.run(go())


def test_beisen_refused_on_a_later_page_is_a_partial_read():
    res = _beisen(fail_second_page=True)
    assert res.ok and res.count == beisen._PAGE_SIZE
    assert res.complete is False and "503" in res.incomplete_reason
    whole = _beisen(fail_second_page=False)
    assert whole.ok and whole.count == beisen._PAGE_SIZE + 5 and whole.complete is True


def _beisen_board(total: int):
    """A Beisen board of `total` postings, served a page at a time."""
    def handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content)["PageIndex"]
        first = page * beisen._PAGE_SIZE
        rows = [{"Id": i, "JobAdName": f"工程师{i}", "PostDate": "2026-11-20"}
                for i in range(first + 1, min(first + beisen._PAGE_SIZE, total) + 1)]
        return httpx.Response(200, json={"Count": total, "Data": rows})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await BeisenClient().fetch(client, "dreame")
    return asyncio.run(go())


def test_beisen_reads_a_board_the_size_of_dreames_whole():
    # 2026-12-08: Dreame's board reported 2,115 postings and the reader's own ceiling was
    # 2,000, so five weekly reads in a row returned the same first 2,000 and none of the rest.
    res = _beisen_board(2115)
    assert res.ok and res.count == 2115 and res.complete is True


def test_beisen_list_longer_than_our_ceiling_is_a_partial_read(monkeypatch):
    monkeypatch.setattr(beisen, "_MAX_PAGES", 3)
    res = _beisen_board(3 * beisen._PAGE_SIZE + 7)
    assert res.ok and res.count == 3 * beisen._PAGE_SIZE
    assert res.complete is False and "page limit" in res.incomplete_reason


# --- Li Auto ------------------------------------------------------------------
def _lixiang(fail_second_page: bool, monkeypatch):
    monkeypatch.setattr(lixiang, "_DETAIL_DELAY_SECONDS", 0)
    monkeypatch.setattr(lixiang, "_PAGE_SIZE", 2)
    items = [{"id": str(i), "title": f"工程师{i}"} for i in range(3)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/job-page"):
            page = int(request.url.params["page"])
            if page == 2 and fail_second_page:
                return httpx.Response(502, text="bad gateway")
            return httpx.Response(200, json={"code": 0, "data": {
                "total_count": 3, "items": items[(page - 1) * 2:(page - 1) * 2 + 2]}})
        return httpx.Response(200, json={"code": 0, "data": {"description": "负责感知算法"}})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await LixiangClient().fetch(client, sorted(lixiang._BOARDS)[0])
    return asyncio.run(go())


def test_lixiang_refused_on_a_later_page_is_a_partial_read(monkeypatch):
    res = _lixiang(True, monkeypatch)
    assert res.ok and res.count == 2 and res.complete is False and "502" in res.incomplete_reason
    whole = _lixiang(False, monkeypatch)
    assert whole.ok and whole.count == 3 and whole.complete is True


# --- Moka ---------------------------------------------------------------------
def test_moka_list_that_breaks_on_a_later_page_is_a_partial_read(monkeypatch):
    """Moka's list calls go through `_post`; the reader's own loop is what is under test."""
    monkeypatch.setattr(moka, "_PAGE_SIZE", 2)
    monkeypatch.setattr(moka, "_DETAIL_DELAY_SECONDS", 0)
    client_impl = MokaClient()
    monkeypatch.setattr(client_impl, "parse_init_data", lambda text: {"org": {"id": "o1"}, "aesIv": "iv"})

    def make_post(break_second_page):
        async def _post(client, path, body, *, iv, referer):
            if path.endswith("/jobs"):
                if body["offset"] == 0:
                    return {"jobs": [{"id": "a", "title": "感知算法工程师"}, {"id": "b", "title": "规划算法工程师"}],
                            "jobStats": {"total": 3}}
                if break_second_page:
                    raise httpx.ReadTimeout("slow")
                return {"jobs": [{"id": "c", "title": "嵌入式工程师"}], "jobStats": {"total": 3}}
            return {"description": "岗位职责"}
        return _post

    async def go(break_second_page):
        monkeypatch.setattr(client_impl, "_post", make_post(break_second_page))
        transport = httpx.MockTransport(lambda r: httpx.Response(200, text="<html></html>"))
        async with httpx.AsyncClient(transport=transport) as client:
            return await client_impl.fetch(client, "robotera/163877")

    part = asyncio.run(go(True))
    assert part.ok and part.count == 2 and part.complete is False and "ReadTimeout" in part.incomplete_reason
    whole = asyncio.run(go(False))
    assert whole.ok and whole.count == 3 and whole.complete is True


# --- ingest -------------------------------------------------------------------
@pytest.fixture()
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        s.add(Company(id="nvidia", name="NVIDIA", ats_vendor="workday",
                      ats_tenant="nvidia.wd5/NVIDIAExternalCareerSite"))
        s.commit()
        yield s


def _rec(i: int, title: str | None = None) -> JobRecord:
    return JobRecord(ats_job_id=f"JR{i}", title=title or f"Engineer {i}", description_raw="CUDA and C++.",
                     apply_channel=f"https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/E_JR{i}",
                     location="Santa Clara")


def _ingest(session, records, now, complete=True, reason=None):
    stats = IngestStats()
    ingest_company(session, session.get(Company, "nvidia"),
                   FetchResult(ok=True, status=200, records=records, complete=complete, incomplete_reason=reason),
                   HeuristicExtractor(), stats, now=now)
    session.flush()
    return stats


def test_a_partial_read_stores_what_it_read_and_closes_nothing(session):
    _ingest(session, [_rec(i) for i in range(1, 6)], T0)
    week = T0 + dt.timedelta(days=7)
    stats = _ingest(session, [_rec(1), _rec(6)], week, complete=False, reason="HTTP 429 after 2 postings")
    jobs = {j.id: j for j in session.execute(select(Job)).scalars()}
    assert all(j.delisted_at is None for j in jobs.values()), "nothing is closed on a partial list"
    assert stats.jobs_delisted == 0 and stats.delisted_jobs == []
    assert stats.jobs_new == 1 and "nvidia:JR6" in jobs, "a new posting on the pages read is stored"
    assert stats.companies_partial == 1 and stats.companies_crawled == 1 and stats.companies_failed == 0
    assert stats.partial_tenants == ["workday:nvidia.wd5/NVIDIAExternalCareerSite (HTTP 429 after 2 postings)"]
    # What was returned carries the new read's date; what was not keeps the old one, which is
    # how it passes out of "live" by itself if no later read returns it.
    as_utc = lambda d: d.replace(tzinfo=UTC) if d.tzinfo is None else d
    assert as_utc(jobs["nvidia:JR1"].verified_at) == week and as_utc(jobs["nvidia:JR2"].verified_at) == T0


def test_a_whole_read_still_closes_what_is_gone(session):
    _ingest(session, [_rec(i) for i in range(1, 6)], T0)
    stats = _ingest(session, [_rec(1), _rec(6)], T0 + dt.timedelta(days=7))
    assert stats.jobs_delisted == 4 and stats.companies_partial == 0
    assert session.get(Job, "nvidia:JR2").delisted_at is not None


def test_a_whole_read_after_a_partial_one_settles_the_board(session):
    _ingest(session, [_rec(i) for i in range(1, 6)], T0)
    _ingest(session, [_rec(1)], T0 + dt.timedelta(days=7), complete=False)
    stats = _ingest(session, [_rec(1), _rec(2), _rec(3)], T0 + dt.timedelta(days=14))
    assert stats.jobs_delisted == 2
    assert session.get(Job, "nvidia:JR2").delisted_at is None and session.get(Job, "nvidia:JR5").delisted_at is not None


# --- first read of a board: no re-posts ---------------------------------------
def test_the_first_read_of_a_board_counts_no_relists(session):
    """An employer that moved boards: its old postings are closed, the new board carries the
    same titles under new ids. Those are the same postings carried over, not re-posts."""
    co = session.get(Company, "nvidia")
    _ingest(session, [_rec(1, "Deal Strategist"), _rec(2, "Flight Test Engineer")], T0)
    _ingest(session, [], T0 + dt.timedelta(days=7))            # the old board answers empty
    assert session.get(Job, "nvidia:JR1").delisted_at is not None
    co.ats_vendor, co.ats_tenant, co.last_crawled_at = "ashby", "nvidia", None   # what `ohp seed` does
    stats = _ingest(session, [_rec(101, "Deal Strategist"), _rec(102, "Flight Test Engineer")],
                    T0 + dt.timedelta(days=14))
    assert stats.jobs_relisted == 0 and stats.jobs_new == 2
    assert session.get(Job, "nvidia:JR101").relist_count == 0
    # From the second read on, a title that returns after closing is a re-post again.
    _ingest(session, [_rec(102, "Flight Test Engineer")], T0 + dt.timedelta(days=21))
    later = _ingest(session, [_rec(102, "Flight Test Engineer"), _rec(103, "Deal Strategist")],
                    T0 + dt.timedelta(days=28))
    assert later.jobs_relisted == 1 and session.get(Job, "nvidia:JR103").relist_count == 1


def test_a_title_from_the_old_board_is_never_a_relist_on_the_new_one(session):
    """Weeks after the move, the employer opens a second requisition with a title the old
    board also carried. The old board's posting did not close and come back: we stopped
    reading that board. Only a posting that closed on the board being read can be re-posted."""
    co = session.get(Company, "nvidia")
    _ingest(session, [_rec(1, "Deal Strategist"), _rec(2, "Flight Test Engineer")], T0)
    co.ats_vendor, co.ats_tenant, co.last_crawled_at = "ashby", "nvidia", None   # what `ohp seed` does
    co.board_since = T0 + dt.timedelta(days=10)
    day = lambda n: T0 + dt.timedelta(days=n)
    first = _ingest(session, [_rec(101, "Deal Strategist"), _rec(102, "Flight Test Engineer")], day(14))
    assert first.jobs_relisted == 0 and first.jobs_delisted == 2, "the old board's rows close on this read"
    # A second opening with an old title, while the first is still up.
    second = _ingest(session, [_rec(101, "Deal Strategist"), _rec(102, "Flight Test Engineer"),
                               _rec(104, "Flight Test Engineer")], day(21))
    extra = session.get(Job, "nvidia:JR104")
    assert second.jobs_relisted == 0 and extra.relist_count == 0
    as_utc = lambda d: d.replace(tzinfo=UTC) if d.tzinfo is None else d
    assert as_utc(extra.first_seen_at) == day(21), "and it does not inherit the old posting's first-seen date"
    # A posting that closes on the new board and returns is a re-post, as before.
    _ingest(session, [_rec(102, "Flight Test Engineer"), _rec(104, "Flight Test Engineer")], day(28))
    assert session.get(Job, "nvidia:JR101").delisted_at is not None
    back = _ingest(session, [_rec(102, "Flight Test Engineer"), _rec(104, "Flight Test Engineer"),
                             _rec(105, "Deal Strategist")], day(35))
    assert back.jobs_relisted == 1 and session.get(Job, "nvidia:JR105").relist_count == 1


# --- a watched board ----------------------------------------------------------
def _board_rec(i: int, title: str) -> JobRecord:
    return JobRecord(ats_job_id=str(i), title=title, description_raw="x", location="Hong Kong",
                     apply_channel=f"https://jobs.ashbyhq.com/uipath/{i}/application",
                     posted_at=T0 - dt.timedelta(days=i))


def test_a_watched_board_read_in_part_reports_nothing_closed_and_forgets_nothing(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    fp = "#partial-board-x8q1-k2p7"
    state = {"result": FetchResult(ok=True, status=200, records=[_board_rec(1, "Sales Manager"), _board_rec(2, "Recruiter"), _board_rec(3, "Engineer")])}
    monkeypatch.setattr(service, "_fetch_board", lambda v, t: state["result"])
    with Session(engine, future=True) as s:
        service._BOARD_CACHE.clear()
        service.watch_intent(s, fp, {"board_url": "https://jobs.ashbyhq.com/uipath"}, now=T0)
        service.check_watches(s, fp, now=T0)
        # The board answers one page and then refuses.
        state["result"] = FetchResult(ok=True, status=200, records=[_board_rec(1, "Sales Manager"), _board_rec(4, "Designer")],
                                      complete=False, incomplete_reason="HTTP 429 after 2 postings")
        service._BOARD_CACHE.clear()
        part = service.check_watches(s, fp, now=T0 + dt.timedelta(days=1))["results"][0]
        assert part["closed_since_last"] == [], "a partial list closes nothing"
        assert [p["ats_job_id"] for p in part["new_matches"]] == ["4"]
        assert "只读到" in part["incomplete"]["zh"] and "not known to be closed" in part["incomplete"]["en"]
        # The next whole read is compared against everything seen so far: 2 and 3 are really gone.
        state["result"] = FetchResult(ok=True, status=200, records=[_board_rec(1, "Sales Manager"), _board_rec(4, "Designer")])
        service._BOARD_CACHE.clear()
        whole = service.check_watches(s, fp, now=T0 + dt.timedelta(days=2))["results"][0]
        assert sorted(c["ats_job_id"] for c in whole["closed_since_last"]) == ["2", "3"]
        assert whole["new_matches"] == [] and "incomplete" not in whole


def test_read_board_says_when_the_list_is_not_whole(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        part = FetchResult(ok=True, status=200, records=[_board_rec(1, "Sales Manager")],
                           complete=False, incomplete_reason="HTTP 429 after 1 postings")
        service._BOARD_CACHE.clear()
        out = service.read_board(s, url="https://jobs.ashbyhq.com/uipath", now=T0, fetch=lambda v, t: part)
        assert out["ok"] and out["complete"] is False and out["incomplete"]["reason"] == "HTTP 429 after 1 postings"
        service._BOARD_CACHE.clear()
        whole = service.read_board(s, url="https://jobs.ashbyhq.com/uipath", now=T0,
                                   fetch=lambda v, t: FetchResult(ok=True, status=200, records=[_board_rec(1, "Sales Manager")]))
        assert whole["complete"] is True and "incomplete" not in whole
        service._BOARD_CACHE.clear()
        down = service.read_board(s, url="https://jobs.ashbyhq.com/uipath", now=T0,
                                  fetch=lambda v, t: FetchResult(ok=False, status=503, error="non-200"))
        assert down["ok"] is False and down["complete"] is False and "incomplete" not in down


# --- the command line ---------------------------------------------------------
def test_ingest_prints_partial_reads_and_does_not_count_them_as_failures(monkeypatch):
    from typer.testing import CliRunner

    import openhire.pipeline as pipeline
    from openhire.cli import app

    stats = IngestStats(companies_crawled=200, companies_failed=2, failed_tenants=["greenhouse:dead0", "lever:dead1"],
                        companies_partial=12, jobs_new=1,
                        partial_tenants=[f"workday:t{i} (HTTP 429 after 40 postings)" for i in range(12)])
    monkeypatch.setattr(pipeline, "run_ingest", lambda **kw: stats)
    res = CliRunner().invoke(app, ["ingest", "--all", "--fail-over", "10"])
    assert res.exit_code == 0, "a partial read is stored, it is not a failed board"
    assert "12 家只读到一部分" in res.output and "不标下架" in res.output
