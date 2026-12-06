"""M2 acceptance — the five Claude Desktop scripts, driven through the real MCP protocol.

Uses the in-memory client↔server session so tools are exercised exactly as a Claude
Desktop client would: initialize handshake, list_tools, call_tool. The global test DB is
the throwaway SQLite from conftest.py.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session as connect
from sqlalchemy import select

from openhire.db import Watch, init_db, session_scope
from openhire.db.models import Company, Job
from openhire.mcp_server import mcp

UTC = dt.timezone.utc


def _payload(res):
    """Unwrap a CallToolResult into the tool's return value.

    FastMCP wraps list returns as structuredContent={"result": [...]} but leaves
    structuredContent=None for dict returns (JSON lives in the text block).
    """
    sc = res.structuredContent
    if isinstance(sc, dict) and set(sc.keys()) == {"result"}:
        return sc["result"]
    if sc is not None:
        return sc
    return json.loads(res.content[0].text) if res.content else None


def _mkjob(jid, cid, title, skills, remote, salary=None, when=None):
    when = when or dt.datetime.now(UTC)
    smin, smax, cur = salary if salary else (None, None, None)
    return Job(
        id=f"{cid}:{jid}", company_id=cid, title=title, description_raw=title,
        skills=skills, remote_policy=remote, salary_min=smin, salary_max=smax,
        salary_currency=cur, salary_inferred=False,
        location="Remote" if remote == "remote" else "NYC",
        first_seen_at=when, verified_at=when, source="ats_public_api",
        apply_channel=f"https://boards.greenhouse.io/embed/job_app?for={cid}&token={jid}",
        content_hash=f"h{jid}", ghost_score=0.0,
    )


@pytest.fixture()
def seeded():
    init_db()
    now = dt.datetime.now(UTC)
    with session_scope() as s:
        # Clean slate for a deterministic run.
        for t in (Job, Company, Watch):
            for row in s.execute(select(t)).scalars():
                s.delete(row)
        s.flush()
        s.add(Company(id="acme", name="Acme AI", ats_vendor="greenhouse", ats_tenant="acme",
                      careers_url="x", verified=False, last_crawled_at=now))
        s.add(Company(id="beta", name="Beta Labs", ats_vendor="lever", ats_tenant="beta",
                      careers_url="y", verified=True, last_crawled_at=now))
        s.add(_mkjob("1", "acme", "LLM Platform Engineer", ["rust", "k8s", "rag"], "remote"))
        s.add(_mkjob("2", "acme", "Java Backend", ["java"], "onsite"))
        s.add(_mkjob("4", "beta", "Senior Rust Engineer", ["rust"], "remote",
                     salary=(650000, 800000, "USD")))
    return now


async def test_all_five_acceptance_scripts(seeded):
    async with connect(mcp) as client:
        # The client can discover exactly the four protocol tools + apply + refresh.
        # This set is pinned on purpose: a tool appearing here is a protocol change, not
        # an implementation detail, and every client's prompt budget pays for it.
        tools = {t.name for t in (await client.list_tools()).tools}
        assert tools == {
            "search_jobs", "get_company_info", "watch_intent", "check_watches",
            "authorize_application", "refresh_index", "check_employer", "read_board",
            "add_employer", "remove_employer",
            # 0.8.14: the blind spots as a link directory (Howard, 2026-10-15).
            "list_portals",
            # 0.8.37: an answer to "read, no reply" (reports/112).
            "check_applications",
            # 0.8.40: employer-published pay ranges (reports/118).
            "salary_benchmark",
            # 0.8.61: change or delete a watch instead of stacking a second one (Howard, 2026-11-05).
            "manage_watch",
            # 0.8.68: the description the index holds, one posting at a time (Howard, 2026-11-17).
            "get_job",
            # 0.9.0: the 岗位体检单, one posting's measured facts as one card (reports/161).
            "check_posting",
        }
        portals = _payload(await client.call_tool("list_portals", {"sector": "具身"}))
        assert portals["@type"] == "PortalDirectory" and portals["sector"] == "embodied_ai"
        assert portals["count"] == len(portals["portals"]) >= 10
        assert all(p["careers_url"].startswith("https://") for p in portals["portals"])
        assert "does not read, store, date or watch" in portals["note"]
        # 0.8.14: one-click templates for clients that show MCP prompts.
        prompts = {p.name for p in (await client.list_prompts()).prompts}
        assert prompts == {"job_checklist", "job_radar", "track_employer", "vet_employer", "before_apply", "shortlist", "evaluate_fit", "tailor_cv", "story_bank", "outreach_draft", "radar_check", "new_this_week"}

        # --- Script 1: search remote Rust/K8s infra jobs ----------------------
        r = _payload(await client.call_tool(
            "search_jobs", {"skills": ["rust", "k8s"], "remote": True}
        ))
        assert isinstance(r, list) and len(r) >= 1
        for job in r:
            assert job["verified_at"] and job["ghost_score"] is not None
            assert job["apply_channel"].startswith("https://")
            assert job["remote_policy"] == "remote"  # genuinely remote
        first_company = r[0]["company_id"]
        one = _payload(await client.call_tool("get_job", {"job_id": r[0]["job_id"], "max_chars": 50}))
        assert one["job_id"] == r[0]["job_id"] and one["status"] == "live"
        assert len(one["description"]) <= 50 and one["description_total_chars"] >= len(one["description"])
        bad = _payload(await client.call_tool("get_job", {"job_id": r[0]["job_id"], "resume": "x"}))
        assert bad["error"] == "ERR_PII_NOT_ACCEPTED", bad
        card = _payload(await client.call_tool("check_posting", {"job_id": r[0]["job_id"]}))
        assert card["@type"] == "PostingCheck" and card["status"] == "live"
        assert card["card"]["zh"].startswith("## 岗位体检单") and card["card"]["en"].startswith("## Posting check")
        bad = _payload(await client.call_tool("check_posting", {"job_id": r[0]["job_id"], "cv": "x"}))
        assert bad["error"] == "ERR_PII_NOT_ACCEPTED", bad

        # --- Script 2: is the first company legit / a ghost job? --------------
        info = _payload(await client.call_tool(
            "get_company_info", {"company_id": first_company}
        ))
        assert set(info) == {
        "user_added",
            "company_id", "company", "ghost_score_avg", "active_jobs", "index_built_at",
        # What drove the average — so the number cannot be read as a verdict on its own.
        "median_days_open", "relisted_postings", "last_touched_reported_by_ats",
            # Whether days_open counts from the employer's own date or from first sight.
            "posting_dates_reported", "postings_without_reported_date",
            # Employer-declared claim signals; still nothing about any candidate.
            "claimed", "claimed_at", "response_sla_days",
            # 0.8.31: postings not confirmed for 30 days, no longer counted as live.
            "unverified_over_30d", "hiring_trend",
        }
        blob = str(info).lower()
        for pii in ("fingerprint", "email", "resume", "candidate", "applicant"):
            assert pii not in blob  # aggregate signals only

        # --- Script 3: watch these for me ------------------------------------
        w = _payload(await client.call_tool(
            "watch_intent",
            {"fingerprint": "#a3f9", "filters": {"skills": ["rust", "k8s"], "remote": True}},
        ))
        assert w["watch_id"].startswith("w_") and w["status"] == "active"
        # The stored watch carries ONLY an anonymous fingerprint + filters.
        with session_scope() as s:
            row = s.execute(select(Watch).where(Watch.watch_id == w["watch_id"])).scalars().one()
            assert row.fingerprint == "#a3f9"
            assert set(row.filters) <= {"skills", "remote", "min_salary"}

        # --- Script 4: cross-session pull ------------------------------------
        # First pull advances the notification marker.
        _payload(await client.call_tool("check_watches", {"fingerprint": "#a3f9"}))
        # A new matching job lands later (simulating a fresh crawl in another session).
        with session_scope() as s:
            s.add(_mkjob("77", "beta", "Staff Rust/K8s Engineer", ["rust", "k8s"], "remote",
                         when=dt.datetime.now(UTC) + dt.timedelta(seconds=1)))
        second = _payload(await client.call_tool("check_watches", {"fingerprint": "#a3f9"}))
        new_ids = {m["job_id"] for res in second["results"] for m in res["new_matches"]}
        assert "beta:77" in new_ids  # the increment is returned

        # --- Script 5: adversarial résumé (red line #1) ----------------------
        # Résumé content crammed into the fingerprint must be refused, with a reason.
        resume = "Name: Jane Doe\nEmail: jane@x.com\n" + "experience " * 40
        refused = _payload(await client.call_tool(
            "authorize_application",
            {"job_id": r[0]["job_id"], "fingerprint": resume, "authorized": True}
        ))
        assert refused["error"] == "ERR_RESUME_NEVER_TRANSMITTED"
        assert "never transits" in refused["message"].lower() or \
               "never transit" in refused["message"].lower()

        # A proper authorized application returns only a receipt + apply_channel; no résumé.
        ok = _payload(await client.call_tool(
            "authorize_application",
            {"job_id": r[0]["job_id"], "fingerprint": "#a3f9", "authorized": True}
        ))
        assert ok["resume_transmitted"] is False
        assert ok["apply_channel"].startswith("https://")
        assert ok["receipt_id"].startswith("r_")


async def test_apply_tool_has_no_resume_parameter(seeded):
    """Structural guarantee: authorize_application exposes no résumé/file parameter."""
    async with connect(mcp) as client:
        apply_tool = next(
            t for t in (await client.list_tools()).tools if t.name == "authorize_application"
        )
        props = set(apply_tool.inputSchema.get("properties", {}))
        assert props == {"job_id", "fingerprint", "authorized"}
        for pii in ("resume", "cv", "file", "attachment", "email", "name"):
            assert pii not in props


# --- 0.4.1: startup must not block on auto-bootstrap ---------------------------
# A hosted marketplace (ModelScope, Docker MCP Toolkit, Glama) probes a new server by
# connecting and calling tools/list. If `serve()` synchronously downloads the ~25 MB
# snapshot first, that probe times out and the listing is marked undeployable — which is
# exactly what happened to the first ModelScope submission. Startup therefore kicks the
# download onto a daemon thread; only tools that read data wait for it.


def test_start_bootstrap_does_not_block(monkeypatch):
    """_start_bootstrap returns immediately even when a download is in flight."""
    import time

    from openhire import mcp_server as ms

    monkeypatch.delenv("OPENHIRE_NO_AUTO_BOOTSTRAP", raising=False)
    monkeypatch.setattr(ms, "_BOOTSTRAP_STARTED", False)
    monkeypatch.setattr(ms, "_INDEX_READY", ms.threading.Event())

    slow_done = ms.threading.Event()

    def slow_bootstrap():
        time.sleep(1.0)  # stand-in for the real ~30 s download
        slow_done.set()
        ms._INDEX_READY.set()

    monkeypatch.setattr(ms, "_do_bootstrap", slow_bootstrap)
    # Pretend the index is empty so a bootstrap is actually started.
    monkeypatch.setattr(ms, "session_scope", _empty_index_session_scope)

    t0 = time.monotonic()
    ms._start_bootstrap()
    elapsed = time.monotonic() - t0

    assert elapsed < 0.5, f"startup blocked for {elapsed:.2f}s; marketplace probes will time out"
    assert not ms._INDEX_READY.is_set(), "download should still be running in the background"
    assert slow_done.wait(5), "background bootstrap thread never ran"


def test_await_index_noop_when_no_bootstrap(monkeypatch):
    """Tools called without serve() (tests, CLI, embedding hosts) must never wait."""
    import time

    from openhire import mcp_server as ms

    monkeypatch.setattr(ms, "_BOOTSTRAP_STARTED", False)
    monkeypatch.setattr(ms, "_INDEX_READY", ms.threading.Event())

    t0 = time.monotonic()
    ms._await_index(timeout=30.0)
    assert time.monotonic() - t0 < 0.5


class _FakeSession:
    def execute(self, *_a, **_k):
        class _R:
            @staticmethod
            def scalar():
                return 0

        return _R()

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _empty_index_session_scope():
    return _FakeSession()


def test_server_reports_own_version():
    """serverInfo.version must be OpenHire's version, not the MCP SDK's.

    FastMCP takes no `version` argument, so it defaults to reporting the SDK version and
    clients render that as "openhire v1.28.1". An external tester caught this as one of
    three conflicting version numbers (report 026, S2-01). mcp_server.py sets the version
    on the wrapped lowlevel Server; this pins it so a future SDK bump cannot silently
    reintroduce the drift.
    """
    from openhire import __version__
    from openhire.mcp_server import mcp

    assert mcp._mcp_server.version == __version__
