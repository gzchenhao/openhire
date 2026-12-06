"""求职看板 (0.9.0, reports/161): one local page from the index on the user's machine. It peeks
at watches and never pulls them, counts "the last seven days" up to the index's newest read,
and is a file that makes no request."""
import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from openhire import dashboard, service
from openhire.db.models import Base, Company, Job, Watch

UTC = dt.timezone.utc
READ = dt.datetime(2026, 11, 30, 19, 0, tzinfo=UTC)      # the index's newest read
NOW = dt.datetime(2026, 12, 6, 12, 0, tzinfo=UTC)        # the day the page is built
FP = "#demo-7c41d2-9be0a5"


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        s.add(Company(id="acme", name="Acme <Robotics>", ats_vendor="greenhouse", ats_tenant="acme", last_crawled_at=READ))

        def add(jid, title, posted_days_before_read, *, verified=READ, delisted=None, first_seen=None):
            posted = READ - dt.timedelta(days=posted_days_before_read)
            s.add(Job(id=f"acme:{jid}", company_id="acme", title=title, description_raw="robots " * 30, skills=["ros"],
                      remote_policy="onsite", location="Austin, TX", first_seen_at=first_seen or posted, posted_at=posted,
                      verified_at=verified, delisted_at=delisted, source="ats_public_api", content_hash=jid,
                      ghost_score=0.0, apply_channel=f"https://boards.greenhouse.io/acme/jobs/{jid}"))

        add("live", "Robotics Engineer", 40)
        add("closed", "Robotics Engineer II", 60, verified=READ - dt.timedelta(days=7), delisted=READ)
        add("stale", "Robotics Technician", 90, verified=READ - dt.timedelta(days=45))
        add("fresh1", "Robotics Engineer, Perception", 2, first_seen=READ)
        add("fresh2", "Robotics Engineer, Controls", 5, first_seen=READ)
        add("old", "Robotics Engineer, Test", 30)
        s.commit()
        noted = dt.datetime(2026, 11, 9, 9, 0, tzinfo=UTC)
        service.check_applications(s, FP, add_job_ids=["acme:live", "acme:closed", "acme:stale"], now=noted)
        service.watch_intent(s, FP, {"title": ["robotics engineer"]}, now=noted)
        service.check_watches(s, FP, now=dt.datetime(2026, 11, 24, 9, 0, tzinfo=UTC))   # the user's last pull
        s.commit()
        yield s


def test_build_reports_applications_and_peeks_at_watches(db):
    before = db.query(Watch).one().last_notified_at
    data = dashboard.build(db, FP, now=NOW)
    assert data["applications"]["counts"] == {"open": 1, "closed": 1, "not_verified_recently": 1, "total": 3}
    (w,) = data["watches"]
    assert w["matching_now"] == 4                      # live, fresh1, fresh2, old ("II" and the technician are not live)
    assert w["new_since_last_check"] == 2              # first seen after the 11-24 pull
    assert w["published_last_7d"] == 2 and [r["job_id"] for r in w["recent"]] == ["acme:fresh1", "acme:fresh2"]
    assert data["index_read_on"] == "2026-11-30", "the seven days end at the index's newest read, not today"
    assert db.query(Watch).one().last_notified_at == before, "building the page must not advance the watch"
    again = service.check_watches(db, FP, now=NOW)
    assert again["new_matches"] == 2, "the real pull still reports what the page only peeked at"


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_page_is_self_contained_escaped_and_plain(db, lang):
    page = dashboard.render_html(dashboard.build(db, FP, now=NOW), lang)
    assert page.startswith("<!doctype html>") and "<script" not in page
    assert "Acme &lt;Robotics&gt;" in page and "Acme <Robotics>" not in page
    css = page.split("<style>")[1].split("</style>")[0]
    assert "http" not in css and "@import" not in css
    assert page.count('class="row"') == 3 and page.count('class="watch"') == 1
    assert "https://github.com/gzchenhao/openhire" in page
    for banned in ("僵尸岗", "幽灵", "ghost", "——", "—"):
        assert banned not in page, banned
    assert ("谁也看不到雇主的收件箱" in page) if lang == "zh" else ("nobody can see an employer's inbox" in page)


def test_empty_state_says_how_to_start(db):
    page = dashboard.render_html(dashboard.build(db, "#someone-else-0000", now=NOW), "zh")
    assert "还没有记下任何岗位" in page and "还没有盯岗" in page


def test_board_watches_are_listed_without_a_live_read(db):
    db.add(Watch(watch_id="w_board", fingerprint=FP, filters={"board_url": "https://jobs.lever.co/okx"}, active=True))
    db.commit()
    data = dashboard.build(db, FP, now=NOW)
    board = [w for w in data["watches"] if w.get("board")]
    assert len(board) == 1 and "matching_now" not in board[0]
    assert "看板不联网" in dashboard.render_html(data, "zh")


def test_module_cannot_call_out():
    import inspect
    src = inspect.getsource(dashboard)
    for token in ("httpx", "requests.", "urllib.request", "aiohttp", "socket.", "webbrowser"):
        assert token not in src


def test_cli_writes_the_page_for_the_only_fingerprint(tmp_path):
    from openhire import cli
    from openhire.db import Application, init_db, session_scope
    from sqlalchemy import delete

    init_db()
    with session_scope() as s:
        s.execute(delete(Application))
        s.execute(delete(Watch))
        if s.get(Company, "dashco") is None:
            s.add(Company(id="dashco", name="Dash Co", ats_vendor="greenhouse", ats_tenant="dashco", last_crawled_at=READ))
            s.add(Job(id="dashco:1", company_id="dashco", title="Controls Engineer", description_raw="x " * 50, skills=["x"],
                      remote_policy="onsite", location="Austin, TX", first_seen_at=READ, posted_at=READ, verified_at=READ,
                      source="ats_public_api", content_hash="d1", ghost_score=0.0,
                      apply_channel="https://boards.greenhouse.io/dashco/jobs/1"))
        s.flush()
        service.check_applications(s, "#only-one-11aa22", add_job_ids=["dashco:1"])
    out = tmp_path / "board.html"
    r = CliRunner().invoke(cli.app, ["dashboard", "--out", str(out), "--lang", "en"])
    assert r.exit_code == 0, r.stdout
    page = out.read_text(encoding="utf-8")
    assert "Controls Engineer" in page and "My job search" in page
