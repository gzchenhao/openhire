"""Known-but-not-indexed employers: "not in the index, and here is why" is an answer.

Ten hot Chinese employers run their careers sites on Feishu Recruitment, whose job-list
API requires a client-computed request signature. We treat that as access control and do
not work around it (reports/014, reports/020). Before this, a search for Momenta got the
same generic "not indexed" hint as a typo and get_company_info raised
ERR_COMPANY_NOT_FOUND, so a seeker could not tell "not here yet" from "we know why".

Nothing in here touches the network: the registry is declarative and the service only
reads it after the live index came up empty.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from openhire import mcp_server, service
from openhire.db.models import Base, Company, Job
from openhire.errors import OpenHireError
from openhire.seed import not_indexed

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 9, 23, tzinfo=UTC)
EM_DASH = chr(0x2014)  # spelled as a code point so this file itself carries none


@pytest.fixture()
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        s.add(Company(id="minieye", name="佑驾创新 MINIEYE", ats_vendor="moka",
                      ats_tenant="minieye", careers_url="x", last_crawled_at=NOW))
        s.add(Job(
            id="minieye:1", company_id="minieye", title="感知算法工程师", description_raw="x",
            skills=["perception", "bev"], remote_policy="onsite", location="Beijing",
            posted_at=NOW, first_seen_at=NOW, verified_at=NOW, source="ats_public_api",
            apply_channel="https://app.mokahr.com/apply/minieye/1#/job/1", content_hash="h1",
            ghost_score=0.0, role_family="engineering",
        ))
        s.commit()
        yield s


# --- the registry itself ------------------------------------------------------------------
FEISHU_IDS = ["momenta", "ponyai", "agibot", "minimax", "zhipu", "sensetime", "limx",
              "xsquare", "spiritai", "booster", "noematrix", "engineai", "flexiv", "baichuan",
              "hesai"]
# 2026-10-08 survey (reports/060): no readable job list on the employer's own site.
OWN_PAGE_IDS = ["deeprobotics", "ai2robotics", "qcraft", "phigent", "noetix",
                "psibot", "inspire", "linkerbot", "lightwheel", "infinigence"]
# 2026-10-20 survey (reports/084): systems not assessed (DingTalk) or not read yet (Moka campus);
# 2026-10-21 Hong Kong survey (reports/086); 2026-10-22 browser check: Horizon is on Dayee wecruit, not assessed.
OTHER_IDS = ["rokae", "horizon", "baai"]
# 2026-10-30 (reports/122): Dover boards (robots.txt closes /api/) and a bot-challenge site.
SURVEY_1030_IDS = ["weave-robotics", "scythe-robotics", "innoviz"]
SURVEY_1103_IDS = ("tesla", "baidu-apollo", "huawei", "xpeng-motors", "byd", "xiaomi-ev", "didi-autonomous", "meituan", "deepmind")
CEASED_IDS = ["haomo"]
# 2026-11-30 (reports/159): Hong Kong finance Workday boards refused three weeks running.
FINANCE_1130_IDS = ("citi-hk", "barclays-hk", "fidelity-intl-hk")
# 2026-12-14 (reports/172): NVIDIA's Workday board, cut short from 11-17, nothing on 12-08 and 12-14.
WORKDAY_1214_IDS = ("nvidia",)
# 2026-12-28 (reports/177): Rippling refused every read of its four employers two weeks running.
RIPPLING_1228_IDS = ("forterra", "foundation-robotics", "mytra", "bonsai-robotics")
# 2026-12-27 and 2026-12-29 censuses (reports/176, reports/179): what they could not read.
CENSUS_IDS = ["transfertech", "asensing", "avatr", "landspace", "autel-robotics", "01ai", "mobvoi", "dptech", "insta360", "agilex", "thundersoft", "neolix", "goertek", "huayou", "eve-energy", "gwm", "smic", "eswin", "medbot", "avic-uas", "uii", "orbbec", "arcsoft", "ingenic", "jcet", "asr-micro", "aubo", "elite-robots", "gdu", "commsat", "guodian-gaoke", "tuopu", "enflame", "shuanghuan", "sanhua", "zd-leader", "liangdao", "desay-sv", "hirain", "everbright-photonics", "calb", "amlogic", "skyverse", "primarius", "tfme", "fudan-micro", "step-electric", "standard-robots", "youibot", "foryou", "zelos", "capchem", "infervision", "caxa"]


def test_registry_holds_the_feishu_employers_nio_the_own_page_ones_and_haomo():
    ids = [e.id for e in not_indexed.NOT_INDEXED]
    assert ids == [*FEISHU_IDS, "nio", *OWN_PAGE_IDS, *OTHER_IDS, *SURVEY_1030_IDS, *SURVEY_1103_IDS, *CEASED_IDS, *FINANCE_1130_IDS, *WORKDAY_1214_IDS, *RIPPLING_1228_IDS, *CENSUS_IDS]
    assert len(set(ids)) == len(ids)
    for e in not_indexed.NOT_INDEXED:
        assert e.aliases, e.id
        # A portal URL is either confirmed (https, employer's own host) or absent; never a guess.
        assert e.careers_url is None or e.careers_url.startswith("https://"), e.id
        assert e.reason_zh
        if e.id in CEASED_IDS:
            # Nobody left to opt in: the entry says so instead of offering scopes.
            assert e.employer_opt_in == {} and e.careers_url is None
            assert e.ats == not_indexed.CEASED_ATS and "ceased operations" in e.reason
            assert "2025-11-29" in e.reason and "2026-09-02" in e.reason
            continue
        assert e.employer_opt_in["scopes"] == ["hire:site:readonly", "hire:site_job_post:readonly"]
        assert "read-only" in e.employer_opt_in["what"]
        assert "never by payment" in e.employer_opt_in["how"]
        assert e.employer_opt_in["summary"]
        if e.id in FEISHU_IDS:
            assert e.ats == "feishu"
            assert "request signature" in e.reason and "access control" in e.reason
            assert "do not work around it" in e.reason
        if e.id in OWN_PAGE_IDS:
            assert e.ats in (not_indexed.OWN_PAGE_ATS, not_indexed.PLATFORM_ONLY_ATS)
            assert "machine-readable careers page" in e.employer_opt_in["summary"]
        if e.id in OTHER_IDS:
            assert e.ats in (not_indexed.DINGTALK_ATS, not_indexed.MOKA_CAMPUS_ATS, not_indexed.DAYEE_ATS)
            assert "not" in e.reason and e.last_checked in ("2026-10-20", "2026-10-21", "2026-10-22")


def test_a_ceased_employer_gets_a_hint_that_sends_the_seeker_nowhere():
    """毫末智行 stopped work in 2025-11; its Moka portal and domain are gone. A seeker who
    types the name must hear that, not a portal URL or a scope to authorise."""
    assert [e.id for e in not_indexed.lookup("毫末")] == ["haomo"]
    assert [e.id for e in not_indexed.lookup("haomo.ai 招聘")] == ["haomo"]
    hint = service.known_not_indexed_hint([not_indexed.by_id("haomo")])
    assert "ceased operations" in hint and "do not send the user anywhere" in hint
    assert "employer_opt_in" not in hint and "scope" not in hint
    info = service.known_not_indexed_info(not_indexed.by_id("haomo"))
    assert info["careers_url"] is None and info["employer_opt_in"] == {}


def test_the_own_page_entries_say_what_the_employer_can_do():
    """The survey's non-Feishu Chinese employers: the reason names the actual obstacle (a
    platform-only presence, a page with no list, a robots-disallowed API) and the opt-in
    is a machine-readable page, an ATS we read, or the Feishu scopes."""
    for cid in OWN_PAGE_IDS:
        hint = service.known_not_indexed_hint([not_indexed.by_id(cid)])
        assert "deliberately NOT in this index" in hint and "machine-readable careers page" in hint
    assert "BOSS直聘" in not_indexed.by_id("deeprobotics").reason
    assert "robots.txt" in not_indexed.by_id("noetix").reason
    assert "JavaScript" in not_indexed.by_id("phigent").reason
    assert [e.id for e in not_indexed.lookup("轻舟智航")] == ["qcraft"]
    assert [e.id for e in not_indexed.lookup("穹彻智能 招聘")] == ["noematrix"]


def test_nio_is_registered_for_its_own_reason_not_feishus():
    """Round 8: 蔚来 got the generic "most likely simply not indexed" while 小马智行 got the
    real answer. NIO's own page publishes the roster and its edge security policy blocks
    this crawler (HTTP 567); the adapter is parked, not missing, and the entry says so."""
    nio = not_indexed.by_id("nio")
    assert nio.name == "蔚来 NIO" and set(nio.aliases) >= {"蔚来", "nio"}
    assert nio.ats == "first-party site (blocked by the site's security policy, HTTP 567)"
    assert nio.careers_url == "https://www.nio.cn/careers/jobs"
    assert nio.reason == (
        "the employer's own careers page publishes the postings, but its edge security "
        "policy blocks this crawler; we do not work around security controls; the adapter "
        "is built and parked until NIO allowlists or authorizes us"
    )
    assert "allowlist" in nio.employer_opt_in["what"].lower()
    assert "allowlisting" in nio.employer_opt_in["summary"]
    assert "567" in nio.confirmed_by and "curl" in nio.confirmed_by
    assert [e.id for e in not_indexed.lookup("蔚来")] == ["nio"]
    assert [e.id for e in not_indexed.lookup("NIO")] == ["nio"]
    assert [e.id for e in not_indexed.lookup("蔚来汽车 招聘")] == ["nio"]
    assert [e.id for e in not_indexed.lookup("nio careers")] == ["nio"]
    assert EM_DASH not in nio.reason and EM_DASH not in nio.reason_zh


@pytest.mark.parametrize("query", ["senior engineer", "union robotics", "Unionpay"])
def test_a_latin_alias_inside_another_word_is_not_a_hit(query):
    """"nio" is inside "senior" and "union"; only a whole word is a question about NIO."""
    assert not_indexed.lookup(query) == []


def test_registry_urls_are_the_confirmed_ones_and_say_what_confirmed_them():
    """Each host was confirmed by one plain GET (2026-09-23); reports/014 showed a 200
    alone is not enough. Nine were confirmed by a <title> naming the employer. SenseTime
    was not: its title was never retrieved, and the entry says what the evidence is."""
    urls = {e.id: e.careers_url for e in not_indexed.NOT_INDEXED}
    assert urls["momenta"] == "https://momenta.jobs.feishu.cn/"
    assert urls["ponyai"] == "https://ponyai.jobs.feishu.cn/ponyai/"
    assert urls["agibot"] == "https://agirobot.jobs.feishu.cn/"
    assert urls["sensetime"] == "https://hr-jobs.sensetime.com/"
    assert urls["limx"] == "https://career.limxdynamics.com/"
    assert urls["minimax"] == "https://vrfi1sk8a0.jobs.feishu.cn/"
    assert urls["zhipu"] == "https://zhipu-ai.jobs.feishu.cn/"
    assert urls["xsquare"] == "https://x2-robot.jobs.feishu.cn/"
    assert urls["spiritai"] == "https://nwd4iy9rd2s.jobs.feishu.cn/"
    assert urls["booster"] == "https://booster.jobs.feishu.cn/"
    assert urls["nio"] == "https://www.nio.cn/careers/jobs"
    # 2026-10-08 survey entries, each confirmed by one plain GET that day.
    assert urls["noematrix"] == "https://flexivrobotics.jobs.feishu.cn/971932"
    assert urls["engineai"] == "https://dx3a2bminsq.jobs.feishu.cn/"
    assert urls["deeprobotics"] == "https://www.deeprobotics.cn/"
    assert urls["ai2robotics"] == "https://ai2robotics.com/joinus/"
    assert urls["qcraft"] == "https://www.qcraft.ai/cn/careers"
    assert urls["phigent"] == "https://www.phigent.ai/"
    assert urls["noetix"] == "https://www.noetixrobotics.com/recruitment/jobs"
    assert urls["haomo"] is None
    # 2026-10-20 survey by the maintainer's local session, each opened in a browser.
    assert urls["flexiv"] == "https://www.flexiv.cn/join"
    assert urls["baichuan"] == "https://careers.baichuan-inc.com/"
    assert urls["psibot"] == "https://www.psibot.ai/careers_zh/"
    assert urls["inspire"] == "https://www.inspire-robots.com/about%20us/joinus/"
    assert urls["linkerbot"] == "https://www.linkerbot.cn/about/join"
    assert urls["lightwheel"] == "https://lightwheel.ai/careers"
    assert urls["infinigence"] == "https://www.infinigence-ai.com/join-usnow.html"
    assert urls["rokae"] == "https://www.rokae.com/cn/about/107/Careers.html"
    assert urls["baai"] == "https://app.mokahr.com/campus-recruitment/baai/42174"
    survey_1020 = {"flexiv", "baichuan", "psibot", "inspire", "linkerbot", "lightwheel", "infinigence", "rokae", "baai"}
    for eid in survey_1020:
        assert "2026-10-20" in not_indexed.by_id(eid).confirmed_by
    # 2026-10-21 Hong Kong survey: found in search results, and the entries say so.
    assert urls["hesai"] == "https://www.hesaitech.com/cn/careers"
    # 2026-10-22: opened in a browser by the local session; Horizon's link redirects to Dayee wecruit.
    assert urls["horizon"] == "https://wecruit.hotjob.cn/SU64819a4f2f9d2433ba8b043a/pb/social.html"
    survey_1021 = {"hesai", "horizon"}
    for eid in survey_1021:
        assert "2026-10-22" in not_indexed.by_id(eid).confirmed_by
        assert "opened in a browser without logging in" in not_indexed.by_id(eid).confirmed_by
    # 2026-10-30: one plain GET each from an unrestricted network; none confirmed by title.
    assert urls["weave-robotics"] == "https://app.dover.com/jobs/weaverobotics"
    assert urls["scythe-robotics"] == "https://app.dover.com/jobs/scytherobotics"
    assert urls["innoviz"] == "https://innoviz.tech/careers"
    for eid in SURVEY_1030_IDS:
        assert "2026-10-30" in not_indexed.by_id(eid).confirmed_by
    assert "robots.txt" in not_indexed.by_id("weave-robotics").reason
    assert "bot-challenge" in not_indexed.by_id("innoviz").reason
    by_title = {e.id for e in not_indexed.NOT_INDEXED if e.confirmed_by == "title"}
    assert by_title == (set(urls) - {"sensetime", "nio", "deeprobotics", "haomo"} - survey_1020 - survey_1021
                        - set(SURVEY_1030_IDS) - (set(SURVEY_1103_IDS) - {"xpeng-motors"}) - set(FINANCE_1130_IDS) - set(WORKDAY_1214_IDS) - set(RIPPLING_1228_IDS) - set(CENSUS_IDS))
    assert "zhipin.com" in not_indexed.by_id("deeprobotics").confirmed_by
    sensetime = not_indexed.by_id("sensetime")
    assert "feishucdn" in sensetime.confirmed_by and "title not retrieved" in sensetime.confirmed_by


def test_registry_does_no_network_and_carries_no_em_dash():
    src = Path(inspect.getsourcefile(not_indexed)).read_text(encoding="utf-8")
    for tok in ("httpx", "requests", "urllib", "aiohttp", "socket"):
        assert tok not in src, f"the registry must be declarative; found {tok!r}"
    assert EM_DASH not in src
    for e in not_indexed.NOT_INDEXED:
        assert EM_DASH not in e.reason and EM_DASH not in e.name
        for v in e.employer_opt_in.values():
            assert EM_DASH not in str(v)


@pytest.mark.parametrize("query,expected", [
    ("Momenta", "momenta"), ("momenta", "momenta"), ("魔门塔", "momenta"),
    ("Pony.ai", "ponyai"), ("小马智行", "ponyai"), ("小马", "ponyai"), ("PONY AI", "ponyai"),
    ("智元", "agibot"), ("AgiBot", "agibot"), ("agirobot", "agibot"),
    ("MiniMax", "minimax"), ("智谱", "zhipu"), ("Zhipu AI", "zhipu"),
    ("商汤", "sensetime"), ("SenseTime", "sensetime"),
    ("逐际动力", "limx"), ("LimX Dynamics", "limx"),
    ("自变量", "xsquare"), ("X Square", "xsquare"),
    ("千寻智能", "spiritai"), ("Spirit AI", "spiritai"),
    ("加速进化", "booster"), ("Booster Robotics", "booster"),
    ("momenta 招聘", "momenta"),          # an alias inside a longer question
])
def test_lookup_resolves_either_language(query, expected):
    hits = not_indexed.lookup(query)
    assert [e.id for e in hits] == [expected], query


def test_lookup_rejects_nothing_and_noise():
    assert not_indexed.lookup("") == []
    assert not_indexed.lookup("a") == []
    assert not_indexed.lookup("Nonexistent Robotics Co") == []
    assert not_indexed.lookup("佑驾") == []


@pytest.mark.parametrize("query", ["千寻位置", "小马拉车", "商汤湾"])
def test_a_two_character_short_form_inside_another_name_is_not_a_hit(query):
    """"千寻" and "小马" are exact aliases and still resolve on their own; inside a longer
    name they are somebody else ("千寻位置" is a positioning company), and answering
    "known, deliberately not indexed" for that would be a false claim about two employers."""
    assert not_indexed.lookup(query) == []


def test_company_info_for_a_look_alike_name_is_still_not_found(session):
    with pytest.raises(OpenHireError) as e:
        service.get_company_info(session, "千寻位置", now=NOW)
    assert e.value.code == "ERR_COMPANY_NOT_FOUND"


# --- search_jobs' empty-result diagnosis --------------------------------------------------
def test_empty_search_for_a_known_employer_says_why_and_where(session):
    d = service.diagnose_empty_search(session, company="Momenta", skills=["bev"])
    assert d["results"] == [] and d["matched"] == 0
    assert d["unknown_companies"] == ["Momenta"]
    assert d["suggestions"] == {}, "no 'did you mean' for an employer we know exactly"
    [k] = d["known_not_indexed"]
    assert k["id"] == "momenta" and k["indexed"] is False and k["ats"] == "feishu"
    assert k["careers_url"] == "https://momenta.jobs.feishu.cn/"
    assert "request signature" in k["reason"] and "access control" in k["reason"]
    assert k["employer_opt_in"]["scopes"] == ["hire:site:readonly", "hire:site_job_post:readonly"]
    # The hint is the sentence an agent will relay: portal, reason, and who can change it.
    assert "https://momenta.jobs.feishu.cn/" in d["hint"]
    assert "deliberately NOT in this index" in d["hint"]
    assert "not a typo" in d["hint"]
    assert "hire:site:readonly" in d["hint"]
    assert EM_DASH not in d["hint"]
    assert d["filters_applied"] == {"company": "Momenta", "skills": ["bev"]}


def test_empty_search_for_a_truly_unknown_employer_keeps_the_generic_hint(session):
    d = service.diagnose_empty_search(session, company="Nonexistent Robotics Co")
    assert "known_not_indexed" not in d
    assert "no company matching" in d["hint"]
    assert EM_DASH not in d["hint"]


def test_known_not_indexed_hint_tells_a_browser_assistant_it_may_read_the_portal(session):
    """0.8.5: an assistant with a browser tool (WorkBuddy, 豆包, Claude with a browser) can
    open a Feishu portal and read it as a person would. The hint says so, and says what
    OpenHire does not do with that page (index, date, watch), so the two are not confused."""
    d = service.diagnose_empty_search(session, company="Momenta")
    assert "browser tool" in d["hint"] and "read the listings as a person would" in d["hint"]
    assert "does not index, date or watch" in d["hint"]
    assert EM_DASH not in d["hint"]


def test_several_registry_matches_take_the_generic_hint_listing_them(session):
    """"robot" is inside AgiBot's, X Square's and Booster's aliases. The structured answer
    is about one employer (one portal, one reason), so with several it would silently be
    about the first; the generic hint lists the candidates instead and asks for one."""
    hits = [e.id for e in not_indexed.lookup("robot")]
    assert len(hits) > 1
    d = service.diagnose_empty_search(session, company="robot")
    assert d["results"] == [] and "known_not_indexed" not in d
    assert d["unknown_companies"] == ["robot"]
    listed = d["suggestions"]["robot"]
    assert len(listed) == len(hits)
    for name in listed:
        assert name in d["hint"]
    assert "Re-ask with one of them" in d["hint"]
    assert EM_DASH not in d["hint"]


def test_indexed_employer_wins_over_the_registry(session):
    # If Momenta ever authorises the scopes and gets indexed, the live index answers and
    # the registry is never consulted, even before the entry is removed.
    session.add(Company(id="momenta", name="Momenta 魔门塔", ats_vendor="feishu",
                        ats_tenant="momenta", careers_url="x", last_crawled_at=NOW))
    session.commit()
    d = service.diagnose_empty_search(session, company="Momenta", required_skills=["bev"])
    assert "known_not_indexed" not in d
    assert "is in the index" in d["hint"]


# --- get_company_info -----------------------------------------------------------------------
def test_company_info_is_a_structured_answer_not_an_error(session):
    for q in ("Momenta", "小马智行", "Pony.ai", "智谱", "booster", "蔚来"):
        info = service.get_company_info(session, q, now=NOW)
        assert info["indexed"] is False and info["company_id"] is None, q
        assert info["careers_url"], q
        if q == "蔚来":
            assert "567" in info["ats"] and "security policy" in info["reason"]
            assert "allowlisting" in info["hint"] and "nio.cn/careers" in info["hint"]
        else:
            assert info["ats"] == "feishu"
            assert "request signature" in info["reason"] and "access control" in info["reason"]
        assert info["employer_opt_in"]["scopes"] == ["hire:site:readonly", "hire:site_job_post:readonly"]
        assert info["claimed"] is False
        assert "hint" in info and info["careers_url"] in info["hint"]
        # No trust signals: we hold none of their postings, and a zero would read as a verdict.
        for absent in ("ghost_score_avg", "active_jobs", "median_days_open", "relisted_postings"):
            assert absent not in info, (q, absent)
        assert EM_DASH not in info["hint"] and EM_DASH not in info["reason"]


def test_company_info_still_raises_for_a_truly_unknown_name(session):
    with pytest.raises(OpenHireError) as e:
        service.get_company_info(session, "Nonexistent Robotics Co", now=NOW)
    assert e.value.code == "ERR_COMPANY_NOT_FOUND"


def test_company_info_indexed_row_is_unchanged(session):
    info = service.get_company_info(session, "佑驾", now=NOW)
    assert info["company_id"] == "minieye" and "indexed" not in info


# --- watch_intent ---------------------------------------------------------------------------
def test_watch_on_a_known_not_indexed_employer_is_refused_with_the_reason(session):
    with pytest.raises(OpenHireError) as e:
        service.watch_intent(session, "#t3st-k2p7-x8q1", {"skills": ["bev"], "company": "Momenta"}, now=NOW)
    assert e.value.code == "ERR_COMPANY_NOT_FOUND"
    assert "request signature" in e.value.message
    assert "https://momenta.jobs.feishu.cn/" in e.value.message
    assert EM_DASH not in e.value.message


# --- the CLI ----------------------------------------------------------------------------------
def test_cli_prints_only_the_chinese_note_for_a_known_employer(monkeypatch):
    """The English hint is written for an agent; a person at the terminal gets the
    Chinese note with the portal, and nothing else about it."""
    from typer.testing import CliRunner

    from openhire.cli import app
    from openhire.db import init_db, session_scope

    init_db()
    with session_scope() as s:
        for t in (Job, Company):
            for row in s.execute(select(t)).scalars():
                s.delete(row)
        s.flush()
        s.add(Company(id="minieye", name="佑驾创新 MINIEYE", ats_vendor="moka",
                      ats_tenant="minieye", careers_url="x", last_crawled_at=NOW))
        # One live row, so this is a company miss and not the "no index yet" branch.
        s.add(Job(
            id="minieye:1", company_id="minieye", title="感知算法工程师", description_raw="x",
            skills=["perception", "bev"], remote_policy="onsite", location="Beijing",
            posted_at=NOW, first_seen_at=NOW, verified_at=NOW, source="ats_public_api",
            apply_channel="https://app.mokahr.com/apply/minieye/1#/job/1", content_hash="h1",
            ghost_score=0.0, role_family="engineering",
        ))
    res = CliRunner().invoke(app, ["search", "--skills", "bev", "--company", "Momenta"])
    assert res.exit_code == 0
    # The console wraps long lines, so compare with every whitespace character removed.
    out = "".join(res.stdout.split())
    assert "Momenta魔门塔未收录" in out
    assert "https://momenta.jobs.feishu.cn/" in out
    assert "deliberatelyNOTinthisindex" not in out
    assert "hire:site:readonly" not in out


# --- the MCP boundary -----------------------------------------------------------------------
def test_tool_docstrings_mention_the_known_not_indexed_answer():
    # Docstrings wrap at 90 columns, so compare with whitespace normalised.
    search_doc = " ".join((mcp_server.search_jobs.__doc__ or "").split())
    info_doc = " ".join((mcp_server.get_company_info.__doc__ or "").split())
    assert "known_not_indexed" in search_doc
    assert "hire:site:readonly" in search_doc and "hire:site_job_post:readonly" in search_doc
    assert "Momenta" in search_doc and "Momenta" in info_doc
    assert "request signature" in search_doc and "request signature" in info_doc
    assert "access control" in info_doc and "employer_opt_in" in info_doc
    # The registered tool descriptions are what the agent actually reads: list them the
    # way a client does (tests/test_privacy.py and test_mcp_acceptance.py do the same).
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    async def _described():
        async with connect(mcp_server.mcp) as client:
            return {t.name: t.description or "" for t in (await client.list_tools()).tools}

    described = asyncio.run(_described())
    assert "known_not_indexed" in described["search_jobs"]
    assert "hire:site_job_post:readonly" in described["get_company_info"]


def test_new_user_facing_strings_carry_no_em_dash():
    src = Path(inspect.getsourcefile(service)).read_text(encoding="utf-8")
    for fn in ("known_not_indexed_hint", "known_not_indexed_info"):
        body = inspect.getsource(getattr(service, fn))
        assert EM_DASH not in body, fn
    assert EM_DASH not in (mcp_server.get_company_info.__doc__ or "")
    assert src.count("known_not_indexed") >= 3


def test_hong_kong_finance_workday_boards_are_portals_not_seeds():
    from openhire.seed import all_candidates
    seeded = {c.slug for c in all_candidates()}
    for eid in FINANCE_1130_IDS:
        e = not_indexed.by_id(eid)
        assert e.sector == "finance" and eid not in seeded
        assert e.ats == not_indexed.WORKDAY_REFUSED_ATS and "429" in e.reason and "read_board" in e.reason
        assert e.careers_url.startswith("https://") and "myworkdayjobs.com" in e.careers_url
    assert [e.id for e in not_indexed.lookup("花旗")] == ["citi-hk"]
    assert {e.id for e in not_indexed.portals("finance")} == set(FINANCE_1130_IDS)


def test_nvidia_is_a_portal_under_the_indexed_companys_own_id(session):
    """2026-12-14 (reports/172). The entry carries the company row's id, so the row that keeps
    the postings read up to 12-07 quotes this reason once `ohp seed` marks it no longer read."""
    from openhire.seed import all_candidates
    assert "nvidia" not in {c.slug for c in all_candidates()}
    e = not_indexed.by_id("nvidia")
    assert e.sector == "ai_infra" and e.ats == not_indexed.WORKDAY_REFUSED_ATS
    assert "429" in e.reason and "read_board" in e.reason and "2026-12-14" in e.reason
    assert e.careers_url == "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
    assert [x.id for x in not_indexed.lookup("英伟达")] == ["nvidia"]
    assert EM_DASH not in e.reason + e.reason_zh
    session.add(Company(id="nvidia", name="NVIDIA", ats_vendor="workday", ats_tenant="nvidia.wd5/NVIDIAExternalCareerSite",
                        careers_url=e.careers_url, last_crawled_at=NOW, retired_at=NOW))
    session.commit()
    note = service.get_company_info(session, "nvidia")["no_longer_read"]
    assert note["why"] == "stopped_reading" and "HTTP 429" in note["zh"] and "read_board" in note["en"]
    assert note["portal"]["careers_url"] == e.careers_url


def test_rippling_employers_are_portals_under_their_own_ids(session):
    """2026-12-28 (reports/177): HTTP 403 on 12-21, 12-22 and 12-28. Blocked means stop."""
    from openhire.seed import all_candidates, sectors
    seeded = {c.slug for c in all_candidates()}
    assert not [c for c in all_candidates() if c.vendor == "rippling"]
    for eid in RIPPLING_1228_IDS:
        e = not_indexed.by_id(eid)
        assert eid not in seeded and sectors.sector_of(eid) is None
        assert e.ats == not_indexed.RIPPLING_REFUSED_ATS and "403" in e.reason and "2026-12-28" in e.reason
        assert "read_board" not in e.reason, "it refused the maintainer's own computer too"
        assert e.careers_url.startswith("https://ats.rippling.com/") and EM_DASH not in e.reason + e.reason_zh
    assert not_indexed.by_id("bonsai-robotics").careers_url == "https://ats.rippling.com/bonsairoboticsmain/jobs"
    session.add(Company(id="mytra", name="Mytra", ats_vendor="rippling", ats_tenant="mytra",
                        careers_url="https://ats.rippling.com/mytra/jobs", last_crawled_at=NOW, retired_at=NOW))
    session.commit()
    note = service.get_company_info(session, "mytra")["no_longer_read"]
    assert note["why"] == "stopped_reading" and "403" in note["zh"]


def test_census_entries_say_what_stood_in_the_way_and_guess_nothing(session):
    """reports/179: what the two domestic censuses could not read, one entry an employer.
    A site that refused our one request has no careers URL here; none claims a browser check
    or a live read that nobody made; none is in the seed table."""
    from openhire.seed import all_candidates, sectors
    seeded = {c.slug for c in all_candidates()}
    assert len(CENSUS_IDS) == 54
    kinds = {}
    for eid in CENSUS_IDS:
        e = not_indexed.by_id(eid)
        kinds[e.ats] = kinds.get(e.ats, 0) + 1
        assert eid not in seeded and sectors.sector_of(eid) is None
        assert e.sector in not_indexed.SECTORS and e.last_checked in ("2026-12-27", "2026-12-29")
        assert "census" in e.confirmed_by or "not confirmed" in e.confirmed_by
        text = e.reason + e.reason_zh + (e.visible_without_login or "") + (e.visible_without_login_zh or "")
        assert "read_board" not in text and EM_DASH not in text
        if e.ats == not_indexed.SITE_REFUSED_ATS:
            assert e.careers_url is None and "we stop rather than work around it" in e.reason and "不绕" in e.reason_zh
        else:
            assert e.careers_url.startswith("https://") and e.visible_without_login_zh
        if e.ats not in (not_indexed.FEISHU_ATS, not_indexed.SITE_REFUSED_ATS):
            assert "Not opened in a browser" in e.visible_without_login or "homepage" in e.visible_without_login
    assert kinds == {not_indexed.FEISHU_ATS: 12, not_indexed.DAYEE_ATS: 4, not_indexed.BEISEN_LEGACY_ATS: 5,
                     not_indexed.BEISEN_OWN_DOMAIN_ATS: 2, not_indexed.PLATFORMS_ONLY_ATS: 9,
                     not_indexed.SITE_REFUSED_ATS: 22}
    assert [e.id for e in not_indexed.lookup("德赛西威")] == ["desay-sv"]
    assert [e.id for e in not_indexed.lookup("SMIC")] == ["smic"]
    hint = service.known_not_indexed_hint(not_indexed.lookup("经纬恒润"))
    assert "do not guess one" in hint and "HTTP 403" in hint
    d = service.list_portals("芯片")
    assert d["sector"] == "semiconductors" and {"中芯国际 SMIC", "奕斯伟 ESWIN"} <= {p["name"] for p in d["portals"]}
    assert service.list_portals("航天")["count"] >= 4


def test_second_census_seeds_are_labelled_and_free_to_extract():
    """reports/179: twenty employers read live on 2026-12-29; none goes to a paid extractor."""
    from openhire.seed import all_candidates, sectors
    seeded = {c.slug: c for c in all_candidates()}
    batch = {"maxscend": "semiconductors", "3peak": "semiconductors", "allwinner": "semiconductors",
             "semitronix": "semiconductors", "bestechnic": "semiconductors", "xinje": "embodied_ai",
             "invt": "embodied_ai", "navinfo": "autonomous_driving", "chcnav": "autonomous_driving",
             "eacon": "autonomous_driving", "westwell": "autonomous_driving", "chery": "autonomous_driving", "ronbay": "battery",
             "cosmx": "battery", "shukun": "ai_infra", "ginlong": "other", "zwsoft": "other",
             "glodon": "other", "hollysys": "other", "wondershare": "other", "rootcloud": "other"}
    for cid, sector in batch.items():
        assert seeded[cid].vendor in ("beisen", "moka")
        assert sectors.sector_of(cid) == sector and sectors.zero_extraction(cid)
    assert len(seeded) == 273
    assert seeded["navinfo"].tenant == "navinfo102" and seeded["3peak"].tenant == "3peakic/67893"
