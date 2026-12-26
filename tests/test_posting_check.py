"""岗位体检单 · check_posting (0.9.0, reports/161): one posting, everything measured about it,
in one fixed shape. The card is printed as it is, so its sections, its wording rules (no
verdict, no score, nothing about why) and its sources are pinned here."""
import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from openhire import cards, service
from openhire.db.models import Base, Company, Job
from openhire.errors import OpenHireError

NOW = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.timezone.utc)
EN_DESC = ("We build autonomous trucks. Requirements: Bachelor's degree in engineering. 6+ years of experience "
           "integrating vehicle systems. If applicable, Acme may provide visa sponsorship for eligible candidates. " * 3)


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        s.add(Company(id="acme", name="Acme Trucks", ats_vendor="greenhouse", ats_tenant="acme", last_crawled_at=NOW))
        s.add(Company(id="lixiang", name="理想汽车", ats_vendor="lixiang", ats_tenant="x", last_crawled_at=NOW))

        def add(jid, title, days, *, company="acme", loc="Mountain View, CA", lo=None, hi=None, cur=None, desc=EN_DESC,
                verified=NOW, delisted=None, posted=True, relist=0, family="engineering"):
            first = NOW - dt.timedelta(days=days)
            s.add(Job(id=f"{company}:{jid}", company_id=company, title=title, description_raw=desc, skills=["x"],
                      remote_policy="onsite", location=loc, first_seen_at=first, posted_at=first if posted else None,
                      verified_at=verified, delisted_at=delisted, source="ats_public_api", content_hash=jid,
                      ghost_score=0.0, relist_count=relist, role_family=family,
                      salary_min=lo, salary_max=hi, salary_currency=cur, salary_period="annual",
                      apply_channel=f"https://boards.greenhouse.io/{company}/jobs/{jid}"))

        add("1", "Senior Vehicle Integration Engineer", 79, lo=150000, hi=185000, cur="USD", relist=1)
        add("1b", "Senior Vehicle Integration Engineer", 30, loc="Dallas, TX")
        for i in range(24):      # peers: enough senior engineering postings with stated pay for quantiles
            add(f"p{i}", "Senior Software Engineer", 10 + i * 5, lo=160000 + i * 1000, hi=210000 + i * 1000, cur="USD")
        add("closed", "Staff Engineer", 50, verified=NOW - dt.timedelta(days=3), delisted=NOW - dt.timedelta(days=2))
        add("stale", "Staff Engineer", 90, verified=NOW - dt.timedelta(days=45))
        add("nocur", "Controls Engineer", 12, lo=120000, hi=140000, cur=None)
        add("zh", "座舱产品经理", 6, company="lixiang", loc="上海", posted=False, family="product",
            desc="1. 负责座舱产品规划；\n2. 本科及以上学历，3年以上产品经理经验。" * 10)
        s.commit()
        yield s


def test_gathers_the_measured_facts_in_one_call(db):
    c = cards.check_posting(db, "acme:1", now=NOW)
    assert c["@type"] == "PostingCheck" and c["status"] == "live" and c["checked_on"] == "2026-12-06"
    assert c["dates"]["days_open"] == 79 and c["dates"]["relist_count"] == 1
    assert c["dates"]["date_source"] == "employer_reported" or c["dates"]["date_source"]
    a = c["among_this_employers_postings"]
    assert a["live_postings"] == 27 and 0 <= a["open_longer_than_pct"] <= 100
    assert [s["location"] for s in c["same_role_other_locations"]] == ["Dallas, TX"]
    assert c["employer"]["hiring_trend"]["new_last_30d"] >= 1
    pay = c["pay"]
    assert pay["stated"] and pay["annual_low"] == 150000 and pay["annual_high"] == 185000
    assert pay["peers"]["postings"] >= service.MIN_PEERS and pay["peers"]["annual_low"]["median"] > 0
    assert pay["peers"]["group"]["role_family"] == "engineering" and pay["peers"]["group"]["seniority"] == ["senior"]
    assert c["requirements"]["min_years"] == 6 and c["requirements"]["visa_sponsorship"] == "offered"
    assert c["apply_channel"].startswith("https://boards.greenhouse.io/acme/")
    assert "description" not in c, "the card is facts about the posting, not its text (get_job has that)"


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_the_card_has_seven_fixed_sections_and_no_verdict(db, lang):
    card = cards.check_posting(db, "acme:1", now=NOW)["card"][lang]
    heads = [ln for ln in card.splitlines() if ln.startswith("**") and ln[2].isdigit()]
    assert [h[2] for h in heads] == list("1234567")
    assert "79" in card and "150,000" in card and "Dallas, TX" in card
    assert "https://github.com/gzchenhao/openhire" in card
    for banned in ("僵尸岗", "幽灵", "假岗位", "ghost", "fake", "别投", "不建议投", "do not apply", "should not apply", "——", "—"):
        assert banned not in card, banned
    assert ("不下结论" in card) if lang == "zh" else ("no verdict" in card)
    # the visa sentence is quoted once, under what to confirm, not twice
    assert card.count("may provide visa sponsorship") == 1


def test_closed_and_unverified_postings_say_so_first(db):
    closed = cards.check_posting(db, "acme:closed", now=NOW)
    assert closed["status"] == "closed" and "已下架" in closed["card"]["zh"] and "2026-12-04" in closed["card"]["zh"]
    assert closed["among_this_employers_postings"] is None, "a closed posting is not ranked among the live ones"
    stale = cards.check_posting(db, "acme:stale", now=NOW)
    assert stale["status"] == "not_verified_recently" and "refresh_index" in stale["card"]["en"]


def test_no_pay_no_date_and_a_chinese_posting(db):
    c = cards.check_posting(db, "lixiang:zh", now=NOW)
    zh = c["card"]["zh"]
    assert c["pay"] == {"stated": False} and "雇主没有写薪资。" in zh and zh.count("雇主没有写薪资") == 1
    assert "最低学历：本科" in zh and "最少年限：3 年" in zh
    assert "签证" not in zh, "a Chinese posting for a role in China is not asked about visas"
    assert c["among_this_employers_postings"] is None, "one live posting is not a distribution"
    assert "首次发现" in zh, "no employer date: days up counts from first sight and says so"


def test_numbers_with_no_currency_are_reported_and_compared_with_nothing(db):
    """139 rows of the 2026-11-30 index carry pay numbers and no currency; the sweep that found
    them crashed the card."""
    c = cards.check_posting(db, "acme:nocur", now=NOW)
    assert c["pay"]["stated"] and c["pay"]["currency"] is None and "peers" not in c["pay"]
    assert "没有写币种" in c["card"]["zh"] and "120,000" in c["card"]["zh"]
    assert "with no currency" in c["card"]["en"]
    assert "没有写币种" in cards.render_html(c, "zh")


def test_unknown_role_family_gets_no_comparison_group(db):
    job = db.get(Job, "acme:1")
    job.role_family = None
    job.title = "Chief Vibes Wrangler"
    db.commit()
    c = cards.check_posting(db, "acme:1", now=NOW)
    assert "peers" not in c["pay"] and "不给同类参照" in c["card"]["zh"]


def test_html_is_self_contained_and_escaped(db):
    job = db.get(Job, "acme:1")
    job.title = "Engineer <script>alert(1)</script>"
    db.commit()
    page = cards.render_html(cards.check_posting(db, "acme:1", now=NOW), "en")
    assert page.startswith("<!doctype html>") and "<script" not in page and "&lt;script&gt;" in page
    assert "http" not in page.split("<style>")[1].split("</style>")[0], "no external request from the page"
    assert page.count("<section>") == 7 and 'class="strip"' in page


def test_unknown_id_is_refused(db):
    with pytest.raises(OpenHireError) as e:
        cards.check_posting(db, "acme:nope", now=NOW)
    assert e.value.code == "ERR_JOB_NOT_FOUND"


def test_cards_module_cannot_call_out():
    import inspect
    src = inspect.getsource(cards)
    for token in ("httpx", "requests.", "urllib.request", "aiohttp", "socket."):
        assert token not in src


def test_cli_prints_the_card_and_writes_the_page(tmp_path, monkeypatch):
    from openhire import cli
    from openhire.db import init_db, session_scope

    init_db()
    with session_scope() as s:
        if s.get(Company, "cardco") is None:
            s.add(Company(id="cardco", name="Card Co", ats_vendor="greenhouse", ats_tenant="cardco", last_crawled_at=NOW))
            s.add(Job(id="cardco:1", company_id="cardco", title="Robotics Engineer", description_raw=EN_DESC, skills=["x"],
                      remote_policy="onsite", location="Austin, TX", first_seen_at=NOW, posted_at=NOW, verified_at=NOW,
                      source="ats_public_api", content_hash="c1", ghost_score=0.0,
                      apply_channel="https://boards.greenhouse.io/cardco/jobs/1"))
    out = tmp_path / "card.html"
    r = CliRunner().invoke(cli.app, ["card", "cardco:1", "--lang", "en", "--html", str(out)])
    assert r.exit_code == 0, r.stdout
    assert "## Posting check · Robotics Engineer" in r.stdout
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")
    bad = CliRunner().invoke(cli.app, ["card", "cardco:nope"])
    assert bad.exit_code == 2


def test_live_is_dated_when_it_was_not_read_today(db):
    """The index is read weekly. "在架" beside today's date reads as "checked today" (the
    ASu-skills maintainer, 2026-12-25): the card says as of which day, and that today's
    status is not verified; read on the same day, it says today."""
    later = cards.check_posting(db, "acme:1", now=NOW + dt.timedelta(days=5))
    assert later["status"] == "live" and later["checked_on"] == "2026-12-11"
    assert "**截至 2026-12-06 在架**" in later["card"]["zh"] and "今天的状态没有核实" in later["card"]["zh"]
    assert "**Live as of 2026-12-06**" in later["card"]["en"] and "today's status is not verified" in later["card"]["en"]
    assert "**在架**" not in later["card"]["zh"]
    assert "截至 2026-12-06" in cards.render_html(later, "zh") and "as of 2026-12-06" in cards.render_html(later, "en")
    same = cards.check_posting(db, "acme:1", now=NOW)
    assert "**在架**" in same["card"]["zh"] and "今天（2026-12-06）仍返回" in same["card"]["zh"]
    assert "截至" not in same["card"]["zh"].split("**2.")[0]
    # The same rule in get_job; a closed posting keeps its own sentence.
    assert "2026-12-06" in service.get_job(db, "acme:1", now=NOW + dt.timedelta(days=5))["status_in_words"]["zh"]
    assert "截至" not in cards.check_posting(db, "acme:closed", now=NOW)["card"]["zh"].split("**2.")[0]


def test_followed_postings_say_as_of_which_day(db):
    out = service.check_applications(db, "#apps-k2p7x8q1z9", add_job_ids=["acme:1"], now=NOW + dt.timedelta(days=5))
    row = out["applications"][0]
    assert row["status_in_words"]["zh"].startswith("截至 2026-12-06 还在雇主系统上")
    assert "as of 2026-12-06" in row["status_in_words"]["en"] and row["verified_at"].startswith("2026-12-06")
