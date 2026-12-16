"""`check_employer`: a checklist of facts with sources and times, never a verdict (reports/065).

Hermetic: every network check is monkeypatched. The load-bearing assertions:
  * an indexed employer gets its own-system facts and the date semantics it deserves;
  * a known-not-indexed employer gets that record, a ceased one gets no domain checks;
  * a vendor-hosted careers page yields no domain to check unless the caller passes one;
  * the register is `pending_user` without a key and names the ways to get it, and is
    `verified` with a key through the injected fetch, never invented;
  * the tool is registered read-only and open-world, says it is not a verdict, and sends
    nothing about the user anywhere (no fingerprint, no résumé field, no key echoed back).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from openhire import config, mcp_server, service
from openhire.db.models import Base, Company, Job
from openhire.errors import OpenHireError
from openhire.verify import checks, employer_check, org_events, sanctions, tianyancha

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 10, 8, tzinfo=UTC)
EM_DASH = chr(0x2014)
REAL_FETCH = tianyancha.fetch_baseinfo  # captured before the autouse fixture replaces it
REAL_DOMAIN_AGE, REAL_WAYBACK, REAL_HOMEPAGE = checks.domain_age, checks.wayback_first_capture, checks.homepage_check


@pytest.fixture()
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine, future=True) as s:
        s.add(Company(id="minieye", name="佑驾创新 MINIEYE", ats_vendor="moka", ats_tenant="minieye/118570",
                      careers_url="https://app.mokahr.com/apply/minieye/118570", last_crawled_at=NOW))
        s.add(Company(id="lixiang", name="理想汽车 Li Auto", ats_vendor="lixiang", ats_tenant="social",
                      careers_url="https://www.lixiang.com/employ/social.html", last_crawled_at=NOW))
        for i in range(3):
            s.add(Job(id=f"minieye:{i}", company_id="minieye", title="感知算法工程师", description_raw="x",
                      skills=["perception"], remote_policy="onsite", location="北京",
                      posted_at=NOW - dt.timedelta(days=10 * (i + 1)), first_seen_at=NOW, verified_at=NOW,
                      source="ats_public_api", apply_channel=f"https://app.mokahr.com/apply/minieye/118570#/job/{i}",
                      content_hash=f"h{i}", ghost_score=0.0, role_family="engineering"))
        s.add(Job(id="lixiang:1", company_id="lixiang", title="自动驾驶感知算法工程师", description_raw="x",
                  skills=["perception"], remote_policy="onsite", location="北京", posted_at=None,
                  first_seen_at=NOW - dt.timedelta(days=15), verified_at=NOW, source="ats_public_api",
                  apply_channel="https://www.lixiang.com/employ/detail/1.html", content_hash="h", ghost_score=0.0,
                  role_family="engineering"))
        s.commit()
        yield s


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Deterministic stand-ins for every network check (looked up at call time)."""
    monkeypatch.setattr(checks, "domain_age", lambda d: {"status": "verified", "registered": "2018-03-01", "age_days": 3000, "note": "域名注册于 2018-03-01"})
    monkeypatch.setattr(checks, "wayback_first_capture", lambda d: {"status": "verified", "first_capture": "2018-05-01", "age_days": 2900, "note": "首次抓取 2018-05-01"})
    monkeypatch.setattr(checks, "homepage_check", lambda d, icp=None, name=None: {"status": "verified", "icp_on_page": ["京ICP备12345678号"], "name_on_page": True, "note": "首页页脚有备案号"})
    monkeypatch.setattr(tianyancha, "fetch_baseinfo", lambda name, key=None: {"status": "pending_user", "note": "没有 TIANYANCHA_API_KEY"})
    monkeypatch.setattr(sanctions, "screen", lambda name, aliases=(), allow_network=True, lists=None: {
        "status": "verified", "note": "没有同名条目", "source": "stub", "matches": []})
    monkeypatch.setattr(org_events, "screen", lambda name, aliases=(), allow_network=True, data=None: {
        "status": "unavailable", "reason": "no_record", "note": "没有条目", "source": "stub", "events": [], "total": 0})


def _run(session, **kw):
    return service.employer_check(session, now=NOW, **kw)


# --- through the service (resolution + domain derivation) -----------------------------------
def test_indexed_employer_on_a_vendor_board_has_facts_but_no_domain_to_check(session):
    res = _run(session, company="minieye")
    by = {i["id"]: i for i in res["checks"]}
    assert by["in_index"]["status"] == "verified"
    assert by["in_index"]["active_jobs"] == 3 and by["in_index"]["posting_dates_reported"] is True
    assert by["domain"]["status"] == "not_applicable" and "domain" in by["domain"]["note"]
    assert by["sanctions_screen"]["status"] == "verified" and by["sanctions_screen"]["matches"] == []
    assert by["registry_record"]["status"] == "pending_user"
    assert res["pending_user"][0]["id"] == "registry_record"
    ways = [h["way"] for h in res["pending_user"][0]["how"]]
    assert ways == ["tianyancha_key", "tianyancha_mcp", "manual_free", "manual_free_hk_overseas"]
    assert "aiqicha.baidu.com" in res["pending_user"][0]["how"][2]["steps"]
    # 0.8.2: a Hong Kong or overseas employer is not in the mainland register; the free ways
    # name the HK Companies Registry, the HK Police Scameter and OpenCorporates.
    hk = res["pending_user"][0]["how"][3]["steps"]
    assert "e-services.cr.gov.hk" in hk and "cyberdefender.hk/scameter" in hk and "opencorporates.com" in hk
    assert res["summary"]["pending_user"] == 1


def test_first_party_employer_derives_its_own_domain_and_dates_are_marked(session):
    res = _run(session, company="理想")
    by = {i["id"]: i for i in res["checks"]}
    assert res["domain"] == "lixiang.com"
    assert by["in_index"]["posting_dates_reported"] is False and "首次抓到" in by["in_index"]["note"]
    assert by["domain_age"]["status"] == "verified" and by["domain_age"]["registered"] == "2018-03-01"
    assert "reason" in by["domain_age"] and "reason" in by["site_history"] and "reason" in by["icp_on_homepage"]
    assert by["site_history"]["source"].startswith("Internet Archive")
    assert by["icp_on_homepage"]["icp_on_page"] == ["京ICP备12345678号"]


def test_explicit_domain_overrides_and_bad_queries_are_refused(session):
    res = _run(session, company="minieye", domain="https://www.minieye.cc/careers")
    assert res["domain"] == "minieye.cc"
    assert {i["id"] for i in res["checks"]} >= {"domain_age", "site_history", "icp_on_homepage"}
    session.add(Company(id="lixin", name="理信科技", ats_vendor="moka", ats_tenant="x", careers_url="x", last_crawled_at=NOW))
    session.commit()
    with pytest.raises(OpenHireError) as ei:
        _run(session, company="理")
    assert ei.value.code == "ERR_AMBIGUOUS_COMPANY"
    with pytest.raises(OpenHireError) as ei:
        _run(session)
    assert ei.value.code == "ERR_BAD_QUERY"


def test_known_not_indexed_employer_gets_its_record_and_no_vendor_domain(session):
    res = _run(session, company="Momenta")
    by = {i["id"]: i for i in res["checks"]}
    assert by["known_not_indexed"]["status"] == "not_applicable"
    assert "签名" in by["known_not_indexed"]["note"] or "访问控制" in by["known_not_indexed"]["note"]
    # momenta.jobs.feishu.cn is the vendor's host, not the employer's domain.
    assert res["domain"] is None and by["domain"]["status"] == "not_applicable"
    assert by["registry_record"]["status"] == "pending_user"


def test_ceased_employer_gets_the_fact_and_nothing_to_check(session):
    res = _run(session, company="毫末")
    by = {i["id"]: i for i in res["checks"]}
    assert by["ceased_operations"]["status"] == "verified" and "停止运营" in by["ceased_operations"]["note"]
    assert by["domain"]["status"] == "not_applicable" and by["registry_record"]["status"] == "not_applicable"
    assert res["pending_user"] == []


def test_unknown_company_with_a_domain_still_gets_domain_checks(session):
    res = _run(session, company="不存在的机器人公司", domain="nobody-robotics.cn")
    by = {i["id"]: i for i in res["checks"]}
    assert by["in_index"]["status"] == "not_verified" and "不说明它有问题" in by["in_index"]["note"]
    assert by["domain_age"]["status"] == "verified"
    res = _run(session, domain="nobody-robotics.cn")
    assert {i["id"] for i in res["checks"]} >= {"in_index", "domain_age", "site_history", "icp_on_homepage"}


def test_posting_red_flags_are_listed_not_judged(session):
    res = _run(session, company="minieye", posting_text="海外高薪客服，包机票包吃住，无需经验")
    by = {i["id"]: i for i in res["checks"]}
    assert by["posting_red_flags"]["status"] == "not_verified"
    assert by["posting_red_flags"]["flags"] == ["海外高薪", "包机票", "包吃住", "无需经验"]
    res = _run(session, company="minieye", posting_text="负责 BEV 感知模型开发，3 年以上经验。")
    assert {i["id"]: i for i in res["checks"]}["posting_red_flags"]["status"] == "verified"


def test_register_with_the_users_key_is_verified_through_the_fetch_never_invented(session, monkeypatch):
    monkeypatch.setattr(tianyancha, "fetch_baseinfo", lambda name, key=None: {
        "status": "verified", "record": {"name": name, "reg_status": "存续", "established": "2013-03-01", "insured_staff": 120},
        "note": "登记在册：存续，成立 2013-03-01，参保人数 120", "source": "天眼查 OpenAPI（你自己的 key，T+1）"})
    res = _run(session, company="minieye")
    by = {i["id"]: i for i in res["checks"]}
    assert by["registry_record"]["status"] == "verified" and by["registry_record"]["record"]["insured_staff"] == 120
    assert res["pending_user"] == []


def test_offline_run_marks_network_items_unavailable(session):
    res = _run(session, company="理想", run_network=False)
    by = {i["id"]: i for i in res["checks"]}
    assert by["domain"]["status"] == "unavailable" and by["registry_record"]["status"] == "unavailable"


def test_network_failure_is_named_as_the_network_not_as_a_missing_record(monkeypatch):
    """0.8.2 (reports/068): run from a restricted network, every domain item came back
    'RDAP 查不到注册日期' as if the registry had no record. A GET that never reached the
    source says nothing about the employer, so it carries reason=network and says so."""
    monkeypatch.setattr(checks, "_get", lambda url, timeout=None: None)
    for fn in (REAL_DOMAIN_AGE, REAL_WAYBACK, REAL_HOMEPAGE):
        out = fn("example.com")
        assert out["status"] == "unavailable" and out["reason"] == "network" and "没有连上" in out["note"], fn.__name__

    class Answered:  # the source was reached and has nothing
        status_code = 404
        text = ""

    monkeypatch.setattr(checks, "_get", lambda url, timeout=None: Answered())
    assert REAL_DOMAIN_AGE("example.com")["reason"] == "no_record"
    assert REAL_WAYBACK("example.com")["reason"] == "http_status"
    assert REAL_HOMEPAGE("example.com")["reason"] == "http_status"


def test_job_id_resolves_the_employer_and_screens_the_stored_posting(session):
    """0.8.2 (reports/068): the assistant checks the role it just found by job_id; the
    employer comes from the row and the red-flag screen reads the stored title and JD."""
    session.add(Job(id="minieye:bad", company_id="minieye", title="海外客服", description_raw="包机票包吃住，无需经验，日结",
                    skills=[], remote_policy="onsite", location="柬埔寨", posted_at=NOW, first_seen_at=NOW, verified_at=NOW,
                    source="ats_public_api", apply_channel="https://app.mokahr.com/apply/minieye/118570#/job/bad",
                    content_hash="hb", ghost_score=0.0, role_family=None))
    session.commit()
    res = _run(session, job_id="minieye:bad")
    by = {i["id"]: i for i in res["checks"]}
    assert res["company"] == "佑驾创新 MINIEYE" and res["query"]["posting_text_source"] == "index"
    assert by["posting_red_flags"]["status"] == "not_verified" and "包机票" in by["posting_red_flags"]["flags"]
    clean = _run(session, job_id="minieye:0")
    # The fixture's stored text is "x": too little to scan, so not a pass (persona night 2026-11-19).
    assert {i["id"]: i for i in clean["checks"]}["posting_red_flags"]["status"] == "not_applicable"
    given = _run(session, job_id="minieye:bad", posting_text="负责 BEV 感知模型开发")
    assert given["query"]["posting_text_source"] == "user"
    assert {i["id"]: i for i in given["checks"]}["posting_red_flags"]["status"] == "verified"
    with pytest.raises(OpenHireError) as ei:
        _run(session, job_id="nobody:1")
    assert ei.value.code == "ERR_JOB_NOT_FOUND"


def test_traditional_character_lures_are_flagged_like_the_simplified_ones():
    flags = checks.red_flags_in("海外高薪，包機票包食宿，無需經驗，日結")
    assert flags == ["海外高薪", "包機票", "包食宿", "日結", "無需經驗"]  # tuple order, not text order
    assert checks.red_flags_in("Senior Perception Engineer, Hong Kong. 5+ years, LiDAR fusion.") == []


def test_tianyancha_dates_are_beijing_midnight():
    # 2013-03-01 00:00 in Beijing is 2013-02-28 16:00 UTC; read in UTC it was a day early.
    assert tianyancha._ms_to_date(1362067200000) == "2013-03-01"
    assert tianyancha._ms_to_date(None) is None


def test_tianyancha_envelope_handling_without_network(monkeypatch):
    class R:
        def __init__(self, status, body):
            self.status_code = status
            self._b = body

        def json(self):
            return self._b

    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append((url, params, headers))
        return R(200, {"error_code": 0, "reason": "ok", "result": {
            "name": "佑驾创新", "regStatus": "存续", "estiblishTime": 1362096000000, "socialStaffNum": 120,
            "creditCode": "9144", "legalPersonName": "x"}})

    monkeypatch.setattr(tianyancha.httpx, "get", fake_get)
    out = REAL_FETCH("佑驾创新", key="k")
    assert out["status"] == "verified" and out["record"]["established"] == "2013-03-01"
    assert calls[0][2]["Authorization"] == "k" and calls[0][1] == {"keyword": "佑驾创新"}
    monkeypatch.setattr(tianyancha.httpx, "get", lambda *a, **k: R(200, {"error_code": 300006, "reason": "余额不足"}))
    out = REAL_FETCH("x", key="k")
    assert out["status"] == "unavailable" and out["reason"] == "key" and "余额不足" in out["note"]
    monkeypatch.setattr(tianyancha.httpx, "get", lambda *a, **k: R(200, {"error_code": 0, "result": {}}))
    assert REAL_FETCH("x", key="k")["status"] == "not_verified"
    # 300000 is 天眼查's "no result": an answer about the name, not a failure of the source.
    monkeypatch.setattr(tianyancha.httpx, "get", lambda *a, **k: R(200, {"error_code": 300000, "reason": "经查无结果"}))
    out = REAL_FETCH("宇树", key="k")
    assert out["status"] == "not_verified" and out["reason"] == "no_record" and "全称" in out["note"]
    monkeypatch.setattr(tianyancha.httpx, "get", lambda *a, **k: R(200, {"error_code": 300004, "reason": "访问频率过快"}))
    assert REAL_FETCH("x", key="k")["reason"] == "rate_limited"
    monkeypatch.delenv(tianyancha.ENV_KEY, raising=False)
    assert REAL_FETCH("x")["status"] == "pending_user"


# --- the MCP boundary -----------------------------------------------------------------------
def test_tool_is_registered_read_only_open_world_and_says_it_is_not_a_verdict():
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    async def _tools():
        async with connect(mcp_server.mcp) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    tools = asyncio.run(_tools())
    t = tools["check_employer"]
    assert t.annotations.readOnlyHint is True and t.annotations.openWorldHint is True
    doc = " ".join((mcp_server.check_employer.__doc__ or "").split())
    for phrase in ("Never a score", "pending_user", "TIANYANCHA_API_KEY", "Nothing about the user", "sanctions_screen", "org_events"):
        assert phrase in doc, phrase
    # 0.8.1: an assistant that already has a 天眼查 tool (Tencent WorkBuddy ships one) fills
    # the register itself; it must not send the user off to buy a key first.
    assert "use it to fill `registry_record` directly instead of sending the user off to apply for a key" in doc
    assert "WorkBuddy" in doc
    assert EM_DASH not in doc and EM_DASH not in employer_check.NOT_A_VERDICT
    assert set(t.inputSchema["properties"]) == {"company", "domain", "posting_text", "job_id", "message_text", "applied_on", "contact_email"}
    assert "job_id" in doc and "reason" in doc


def test_result_carries_no_user_data_and_no_key(session, monkeypatch):
    monkeypatch.setenv(tianyancha.ENV_KEY, "secret-key-value")
    res = _run(session, company="minieye")
    blob = str(res)
    assert "secret-key-value" not in blob
    for forbidden in ("fingerprint", "resume", "résumé"):
        assert forbidden not in blob.lower()
    assert res["not_a_verdict"].startswith("These are facts")


def test_a_pasted_message_is_scanned_here_and_outsourcing_words_are_only_named(monkeypatch):
    """reports/108: the scams people describe happen in private messages, and "卖人头"
    outsourcing was a concrete harm; both are named, neither is judged."""
    from openhire import service as svc
    msg = "你好，岗位已通过，先加我微信，下载我们的会议app，交300元体检费，入职后派遣到甲方驻场。"
    out = svc.employer_check(None, message_text=msg, run_network=False)
    assert out["@type"] == "MessageScan" and "not stored or sent anywhere" in out["privacy"]
    by_id = {c["id"]: c for c in out["checks"]}
    flags = by_id["message_red_flags"]["flags"]
    assert {"加我微信", "下载", "app", "体检费"} <= set(flags) and by_id["message_red_flags"]["status"] == "not_verified"
    words = by_id["outsourcing_words"]["words"]
    assert {"派遣", "甲方", "驻场"} <= set(words) and by_id["outsourcing_words"]["status"] == "pending_user"
    assert "不是结论" in by_id["outsourcing_words"]["note"]
    clean = svc.employer_check(None, message_text="感谢投递，下周二面试，地址见官网。", run_network=False)
    assert {c["id"]: c["status"] for c in clean["checks"]} == {"message_red_flags": "verified", "outsourcing_words": "not_applicable"}


def test_message_text_is_refused_on_the_hosted_endpoint(monkeypatch):
    monkeypatch.setenv("OPENHIRE_HOSTED", "1")
    monkeypatch.setattr(mcp_server, "_await_index", lambda: None)
    out = mcp_server.check_employer(message_text="加我微信")
    assert out["error"] == "ERR_LOCAL_ONLY" and "never goes through a server" in out["message"]


def test_a_placeholder_posting_is_not_scanned_as_clean(session):
    # "详见岗位JD" twice (persona night 2026-11-19) read as "no red flags found".
    res = _run(session, company="minieye", posting_text="详见岗位JD\n\n详见岗位JD")
    item = {i["id"]: i for i in res["checks"]}["posting_red_flags"]
    assert item["status"] == "not_applicable" and "不要说成" in item["note"]


def test_a_placeholder_in_the_index_is_not_scanned_as_clean(session):
    session.add(Job(id="minieye:ph", company_id="minieye", title="校园人才引力官（深圳）招聘专员",
                    description_raw="详见岗位JD\n\n详见岗位JD", skills=[], remote_policy="onsite", location="深圳",
                    first_seen_at=NOW, verified_at=NOW, source="ats_public_api", content_hash="ph",
                    apply_channel="https://app.mokahr.com/apply/minieye/118570#/job/ph", ghost_score=0.0))
    session.commit()
    item = {i["id"]: i for i in _run(session, job_id="minieye:ph")["checks"]}["posting_red_flags"]
    assert item["status"] == "not_applicable"


def test_unreachable_homepage_after_no_rdap_record_is_not_blamed_on_the_network(session, monkeypatch):
    # Persona night 2026-11-23: RDAP said no record, the homepage line said "the network, not the site".
    monkeypatch.setattr(checks, "domain_age", lambda d: {"status": "unavailable", "reason": "no_record", "note": "RDAP 没有这个域名的注册记录"})
    monkeypatch.setattr(checks, "homepage_check", lambda d, icp=None, name=None: {"status": "unavailable", "reason": "network", "note": "说明的是这次查询的网络，不是这个站"})
    res = _run(session, domain="nobody-robotics.com")
    home = {i["id"]: i for i in res["checks"]}["icp_on_homepage"]
    assert home["reason"] == "no_registration" and "核对域名拼写" in home["note"]
    # A .cn name has no RDAP record as a matter of course; the network note stays.
    res = _run(session, domain="nobody-robotics.cn")
    assert {i["id"]: i for i in res["checks"]}["icp_on_homepage"]["reason"] == "network"


# --- .hk domains: the registration date comes from the .hk registry's whois (2026-12-15) ---

HKIRC_REPLY = """
----------------------------------------------------------------------
Whois server by HKIRC
----------------------------------------------------------------------

Domain Name Information:

Domain Name:  FUTUREVISION.HK
Domain Name Commencement Date: 27-11-2026
Expiry Date: 27-11-2027
Re-registration Status:  Complete
Domain Status: Active

Registrar Name: Alibaba Cloud Computing Ltd.
"""


def _no_rdap(monkeypatch):
    def never(url, **kw):
        raise AssertionError("a .hk name must not be asked of RDAP: " + url)
    monkeypatch.setattr(checks, "_get", never)


def test_hk_domain_age_is_read_from_the_hk_registry(monkeypatch):
    """futurevision.hk (a fraudulent JobsDB hirer, closed 2026-12-14) was 18 days old and the
    check said 'RDAP has no record: usually not registered or misspelled', because .hk is not
    in the RDAP bootstrap. The registry's whois carries the commencement date."""
    _no_rdap(monkeypatch)
    asked = []
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: asked.append(d) or HKIRC_REPLY)
    out = REAL_DOMAIN_AGE("FutureVision.HK.")
    assert asked == ["futurevision.hk"]
    assert out["registered"] == "2026-11-27" and out["source"] == checks.HKIRC_SOURCE
    assert out["age_days"] == (dt.date.today() - dt.date(2026, 11, 27)).days
    assert out["status"] == ("verified" if out["age_days"] >= checks.MIN_DOMAIN_AGE_DAYS else "not_verified")
    assert "2026-11-27" in out["note"] and "RDAP" not in out["note"]

    old = HKIRC_REPLY.replace("27-11-2026", "04-05-2004")
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: old)
    aged = REAL_DOMAIN_AGE("hkirc.hk")
    assert aged["status"] == "verified" and aged["registered"] == "2004-05-04" and "不足" not in aged["note"]


def test_hk_registry_answers_are_told_apart(monkeypatch):
    _no_rdap(monkeypatch)
    # The registry says the name is free: a record that does not exist, in its own words.
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: "The domain has not been registered.\n")
    free = REAL_DOMAIN_AGE("nobody-robotics.hk")
    assert free["status"] == "unavailable" and free["reason"] == "no_record" and "没有注册" in free["note"]
    # The registry could not be reached: about this query, not about the domain.
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: None)
    down = REAL_DOMAIN_AGE("nobody-robotics.hk")
    assert down["status"] == "unavailable" and down["reason"] == "network" and "没有连上" in down["note"]
    # A bare code (seen live: "CMM174") is neither a record nor "not registered".
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: "CMM174\n")
    code = REAL_DOMAIN_AGE("hsbc.com.hk")
    assert code["status"] == "unavailable" and code.get("reason") is None
    assert "没有注册日期" in code["note"] and "registered" not in code
    # A date the calendar does not have is not a date.
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: HKIRC_REPLY.replace("27-11-2026", "31-02-2026"))
    assert REAL_DOMAIN_AGE("futurevision.hk")["status"] == "unavailable"


def test_only_a_plain_hk_domain_name_reaches_the_registry(monkeypatch):
    _no_rdap(monkeypatch)

    def never(d, timeout=None):
        raise AssertionError("not a domain name, must not go on the wire: " + repr(d))
    monkeypatch.setattr(checks, "_whois_hk", never)
    for bad in ("help\r\nevil.hk", "evil.hk\nx.hk", "a b.hk", "-x.hk", "x_y.hk", ".hk", "a..hk", "x" * 64 + ".hk"):
        out = REAL_DOMAIN_AGE(bad)
        assert out["status"] == "unavailable" and out["reason"] == "no_record", bad
    assert checks.is_hk_domain("shop.com.hk") and checks.is_hk_domain("A.HK.")
    assert not checks.is_hk_domain("hk.example.com") and not checks.is_hk_domain("thk") and not checks.is_hk_domain(None)


def test_whois_hk_sends_one_line_and_reads_to_the_end(monkeypatch):
    sent, closed = [], []

    class Conn:
        def __init__(self):
            self.parts = [HKIRC_REPLY[:40].encode(), HKIRC_REPLY[40:].encode(), b""]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            closed.append(True)

        def sendall(self, data):
            sent.append(data)

        def recv(self, n):
            return self.parts.pop(0)

    where = []
    monkeypatch.setattr(checks.socket, "create_connection", lambda addr, timeout=None: where.append((addr, timeout)) or Conn())
    assert checks._whois_hk("futurevision.hk", timeout=3) == HKIRC_REPLY
    assert where == [(("whois.hkirc.hk", 43), 3)] and sent == [b"futurevision.hk\r\n"] and closed == [True]

    def refused(addr, timeout=None):
        raise OSError("refused")
    monkeypatch.setattr(checks.socket, "create_connection", refused)
    assert checks._whois_hk("futurevision.hk") is None


def test_checklist_names_the_hk_registry_as_source_and_in_the_privacy_note(session, monkeypatch):
    _no_rdap_calls = []
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: _no_rdap_calls.append(d) or HKIRC_REPLY)
    monkeypatch.setattr(checks, "domain_age", REAL_DOMAIN_AGE)
    res = _run(session, domain="futurevision.hk")
    age = {i["id"]: i for i in res["checks"]}["domain_age"]
    assert age["registered"] == "2026-11-27" and age["source"] == checks.HKIRC_SOURCE
    assert "HKIRC" in res["privacy"] and "RDAP" not in res["privacy"]
    assert _no_rdap_calls == ["futurevision.hk"]
    # Any other suffix still says RDAP, and still uses the RDAP source label.
    monkeypatch.setattr(checks, "domain_age", lambda d: {"status": "verified", "registered": "2018-03-01", "age_days": 3000, "note": ""})
    res = _run(session, domain="nobody-robotics.com")
    assert "RDAP" in res["privacy"] and "HKIRC" not in res["privacy"]
    assert {i["id"]: i for i in res["checks"]}["domain_age"]["source"].startswith("RDAP")


def test_unreachable_homepage_after_the_hk_registry_says_not_registered(session, monkeypatch):
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: "The domain has not been registered.\n")
    monkeypatch.setattr(checks, "domain_age", REAL_DOMAIN_AGE)
    monkeypatch.setattr(checks, "homepage_check", lambda d, icp=None, name=None: {"status": "unavailable", "reason": "network", "note": "说明的是这次查询的网络，不是这个站"})
    home = {i["id"]: i for i in _run(session, domain="nobody-robotics.hk")["checks"]}["icp_on_homepage"]
    assert home["reason"] == "no_registration" and ".hk 注册局" in home["note"] and "RDAP" not in home["note"]


# --- from a seeker's own case (2026-12-15, reports/174) --------------------------------------

class _Reply:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code, self._payload, self.text = status_code, payload, text

    def json(self):
        return self._payload


def test_a_country_suffix_rdap_does_not_serve_is_not_called_unregistered(monkeypatch):
    """rdap.org answers 404 for every name under a registry it does not serve. That was
    read out as 'usually not registered or misspelled' for a live domain."""
    monkeypatch.setattr(checks, "_get", lambda url, timeout=None: _Reply(404))
    out = REAL_DOMAIN_AGE("some-employer.com.sg")
    assert out["status"] == "unavailable" and out["reason"] == "suffix_not_covered"
    assert "说明不了这个域名" in out["note"] and ".sg" in out["note"]
    assert "拼错" not in out["note"] and "没有注册或" not in out["note"]
    # A generic suffix is served by RDAP: there a 404 still means no record.
    assert REAL_DOMAIN_AGE("nobody-robotics.com")["reason"] == "no_record"
    # .cn keeps its own sentence.
    assert ".cn 域名常见" in REAL_DOMAIN_AGE("nobody-robotics.cn")["note"]


def test_a_homepage_that_answered_never_sits_under_not_registered(session, monkeypatch):
    """Two items of one answer may not contradict each other: the homepage was read, so the
    domain is in use, whatever the registration lookup failed to find."""
    monkeypatch.setattr(checks, "domain_age", lambda d: {
        "status": "unavailable", "reason": "no_record",
        "note": "RDAP 没有这个域名的注册记录（HTTP 404；通用后缀查不到通常说明域名没有注册或拼错了，先核对拼写）"})
    by = {i["id"]: i for i in _run(session, domain="live-employer.com")["checks"]}
    assert by["icp_on_homepage"]["status"] == "verified"
    age = by["domain_age"]
    assert age["status"] == "unavailable" and age["reason"] == "lookup_inconclusive"
    assert "域名在用" in age["note"] and "拼错" not in age["note"] and "不说明域名没有注册" in age["note"]
    # The homepage did not answer either: the earlier pairing (no_registration) still holds.
    monkeypatch.setattr(checks, "homepage_check", lambda d, icp=None, name=None: {"status": "unavailable", "reason": "network", "note": "x"})
    by = {i["id"]: i for i in _run(session, domain="nobody-robotics.com")["checks"]}
    assert by["domain_age"]["reason"] == "no_record" and by["icp_on_homepage"]["reason"] == "no_registration"


def test_a_registration_date_is_asked_of_the_registry_once_a_day(monkeypatch, tmp_path):
    """HKIRC limits how often one address may ask; a date does not change within a day."""
    monkeypatch.setattr(config, "CLIENT_HOME", tmp_path)
    monkeypatch.delenv("OPENHIRE_HOSTED", raising=False)
    asked = []
    monkeypatch.setattr(checks, "_whois_hk", lambda d, timeout=None: asked.append(d) or HKIRC_REPLY)
    first = REAL_DOMAIN_AGE("futurevision.hk")
    again = REAL_DOMAIN_AGE("FutureVision.hk.")
    assert asked == ["futurevision.hk"]
    assert again["registered"] == first["registered"] == "2026-11-27" and again["age_days"] == first["age_days"]
    assert again["from_kept_answer"] is True and again["source"] == checks.HKIRC_SOURCE and "from_kept_answer" not in first
    kept = json.loads((tmp_path / "domain_age.json").read_text(encoding="utf-8"))
    assert set(kept) == {"futurevision.hk"} and set(kept["futurevision.hk"]) == {"registered", "source", "looked_up_at"}
    # A new process reads the file; a day later the registry is asked again.
    checks._DOMAIN_AGE_MEMORY.clear()
    assert REAL_DOMAIN_AGE("futurevision.hk")["from_kept_answer"] is True and len(asked) == 1
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=25)).isoformat(timespec="seconds")
    kept["futurevision.hk"]["looked_up_at"] = old
    (tmp_path / "domain_age.json").write_text(json.dumps(kept), encoding="utf-8")
    checks._DOMAIN_AGE_MEMORY.clear()
    assert "from_kept_answer" not in REAL_DOMAIN_AGE("futurevision.hk") and len(asked) == 2


def test_only_an_answer_with_a_date_is_kept_and_the_hosted_endpoint_writes_no_file(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CLIENT_HOME", tmp_path)
    monkeypatch.delenv("OPENHIRE_HOSTED", raising=False)
    calls = []
    monkeypatch.setattr(checks, "_get", lambda url, timeout=None: calls.append(url) or None)
    assert REAL_DOMAIN_AGE("example.com")["reason"] == "network"
    assert REAL_DOMAIN_AGE("example.com")["reason"] == "network"
    assert len(calls) == 2 and not (tmp_path / "domain_age.json").exists()
    monkeypatch.setattr(checks, "_get", lambda url, timeout=None: calls.append(url) or _Reply(404))
    REAL_DOMAIN_AGE("nobody-robotics.com"); REAL_DOMAIN_AGE("nobody-robotics.com")
    assert len(calls) == 4 and not (tmp_path / "domain_age.json").exists()

    monkeypatch.setenv("OPENHIRE_HOSTED", "1")
    rdap = _Reply(200, {"events": [{"eventAction": "registration", "eventDate": "2015-06-01T00:00:00Z"}]})
    monkeypatch.setattr(checks, "_get", lambda url, timeout=None: calls.append(url) or rdap)
    assert REAL_DOMAIN_AGE("unitree.com")["registered"] == "2015-06-01"
    assert REAL_DOMAIN_AGE("unitree.com")["from_kept_answer"] is True and len(calls) == 5
    assert not (tmp_path / "domain_age.json").exists()


def test_dates_are_put_side_by_side_without_a_conclusion(session, monkeypatch):
    """The case: a domain registered 12 days before the seeker applied. Each date sat in a
    different item; nothing put them next to each other."""
    monkeypatch.setattr(checks, "domain_age", lambda d: {"status": "not_verified", "registered": "2026-11-27", "age_days": 18,
                                                         "note": "域名注册于 2026-11-27，18 天，不足 180 天", "source": checks.HKIRC_SOURCE})
    monkeypatch.setattr(checks, "wayback_first_capture", lambda d: {"status": "unavailable", "reason": "no_record", "note": "没有存档"})
    res = _run(session, company="某招聘方", domain="futurevision.hk", applied_on="2026-12-09")
    side = res["dates_side_by_side"]
    assert [(r["what"], r["date"]) for r in side["rows"]] == [("domain_registered", "2026-11-27"), ("you_applied", "2026-12-09")]
    assert side["days_after_domain_registration"] == {"you_applied": 12}
    for text in (side["zh"], side["en"]):
        assert EM_DASH not in text
    assert "不是结论" in side["zh"] and "not as a conclusion" in side["en"]
    for word in ("骗", "假", "scam", "fake", "可疑", "suspicious"):
        assert word not in side["zh"] and word not in side["en"]

    # With a job_id the posting's own date joins; without the employer's date, the day we first read it.
    monkeypatch.setattr(checks, "domain_age", lambda d: {"status": "verified", "registered": "2018-03-01", "age_days": 3000, "note": "x"})
    rows = _run(session, job_id="minieye:0", domain="minieye.cc")["dates_side_by_side"]["rows"]
    assert ("posting_published", (NOW - dt.timedelta(days=10)).date().isoformat()) in [(r["what"], r["date"]) for r in rows]
    rows = _run(session, job_id="lixiang:1")["dates_side_by_side"]["rows"]
    assert "posting_first_seen" in [r["what"] for r in rows] and "posting_published" not in [r["what"] for r in rows]
    # One date alone is not a comparison.
    assert _run(session, company="minieye")["dates_side_by_side"] is None
    out = service.employer_check  # a date that is not a date is refused, not guessed
    with pytest.raises(OpenHireError) as e:
        out(session, now=NOW, company="minieye", applied_on="上周三")
    assert e.value.code == "ERR_BAD_QUERY"


# --- the other side's e-mail address (reports/174, item 7; 0.9.14) ------------------------

def test_a_public_mailbox_is_reported_as_such_and_nothing_is_looked_up(session, monkeypatch):
    asked = []
    monkeypatch.setattr(checks, "domain_age", lambda d: asked.append(d) or {"status": "verified", "registered": "2018-03-01"})
    res = _run(session, contact_email="Hiring.Team@QQ.com")
    by = {i["id"]: i for i in res["checks"]}
    item = by["contact_email"]
    assert item["status"] == "not_verified" and item["public_mailbox"] is True and item["mail_domain"] == "qq.com"
    assert "公共邮箱" in item["note"] and "说明不了对方是哪家公司" in item["note"]
    # A public mailbox is not the company's domain: nothing is looked up for it.
    assert asked == [] and res["domain"] is None and by["domain"]["status"] == "not_applicable"
    # The address itself appears nowhere in the answer, only its domain.
    assert "hiring.team" not in json.dumps(res, ensure_ascii=False).lower()
    assert res["query"]["contact_email_domain"] == "qq.com" and "contact_email" not in res["query"]
    assert checks.is_public_mail("vip.163.com") and not checks.is_public_mail("chozan.co")


def test_an_own_domain_address_is_looked_up_when_no_website_is_known(session, monkeypatch):
    asked = []
    monkeypatch.setattr(checks, "domain_age", lambda d: asked.append(d) or {
        "status": "not_verified", "registered": "2026-11-27", "age_days": 18, "note": "x", "source": checks.HKIRC_SOURCE})
    res = _run(session, contact_email="hr@FutureVision.hk", applied_on="2026-12-09")
    by = {i["id"]: i for i in res["checks"]}
    assert asked == ["futurevision.hk"] and res["domain"] == "futurevision.hk" and res["domain_source"] == "contact_email"
    assert by["contact_email"]["status"] == "not_applicable" and "取自对方的邮箱" in by["contact_email"]["note"]
    assert res["dates_side_by_side"]["days_after_domain_registration"] == {"you_applied": 12}
    assert "contact address but its domain" in res["privacy"]


def test_an_address_is_compared_with_the_website_domain(session):
    same = {i["id"]: i for i in _run(session, domain="unitree.com", contact_email="jobs@hr.unitree.com")["checks"]}
    assert same["contact_email"]["status"] == "verified" and "同一个" in same["contact_email"]["note"]
    res = _run(session, domain="unitree.com", contact_email="jobs@unitree-careers.com")
    other = {i["id"]: i for i in res["checks"]}["contact_email"]
    assert other["status"] == "not_verified" and other["website_domain"] == "unitree.com"
    assert "unitree-careers.com" in other["note"] and "两个不一样" in other["note"]
    assert res["domain"] == "unitree.com" and res["domain_source"] == "user"  # the website wins
    for word in ("骗", "假", "可疑", "scam", "fake"):
        assert word not in other["note"] and word not in same["contact_email"]["note"]


def test_a_contact_email_that_is_not_one_address_is_refused(session):
    for bad in ("hr at futurevision", "a@b.com, c@d.com", "@qq.com", "hr@"):
        with pytest.raises(OpenHireError) as e:
            _run(session, contact_email=bad)
        assert e.value.code == "ERR_BAD_QUERY", bad
