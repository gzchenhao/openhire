"""Employer claim → response_sla_days. The protocol's one employer-declared field.

Why it was null from 0.1 to 0.5, and why that was never a bug: we cannot observe a reply.
The application deep-links to the employer's own site and never touches this server
(`Application.delivered_via` is always "employer_site", and the table carries no PII by a
CI-enforced rule), so response time is structurally unmeasurable from here. Inferring it
would mean either handling the application or handling the reply — both cross the first
privacy red line. The only honest source is the employer saying it themselves.

What was actually missing was the place to put the answer when one arrives.
"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from openhire import service
from openhire.db import Application, Company, Job, init_db, session_scope

NOW = dt.datetime(2026, 9, 14, tzinfo=dt.timezone.utc)


@pytest.fixture()
def seeded():
    init_db()
    with session_scope() as s:
        for t in (Application, Job, Company):
            for row in s.execute(select(t)).scalars():
                s.delete(row)
        s.flush()
        s.add_all([
            Company(id="claimed", name="Claimed Co", ats_vendor="greenhouse", ats_tenant="c"),
            Company(id="unclaimed", name="Unclaimed Co", ats_vendor="greenhouse", ats_tenant="u"),
        ])
        for cid in ("claimed", "unclaimed"):
            s.add(Job(
                id=f"{cid}:1", company_id=cid, title="Engineer", location="Remote",
                remote_policy="remote", skills=["python"], role_family="engineering",
                source="ats_public_api", first_seen_at=NOW, posted_at=NOW,
                verified_at=NOW, apply_channel=f"https://x.test/{cid}", content_hash=cid,
            ))
        s.flush()
    yield


def _sla(company_id: str) -> int | None:
    with session_scope() as s:
        return service.search_jobs(s, company=company_id, now=NOW, limit=1)[0]["response_sla_days"]


def test_unclaimed_employer_reports_null_not_a_guess(seeded):
    assert _sla("unclaimed") is None


def test_claim_declares_the_window_for_that_employers_postings(seeded):
    with session_scope() as s:
        c = s.get(Company, "claimed")
        c.verified, c.response_sla_days, c.claimed_at = True, 7, NOW
    assert _sla("claimed") == 7
    assert _sla("unclaimed") is None, "a claim must not leak to anyone else"


def test_the_declaration_lives_on_the_company_so_later_roles_inherit_it(seeded):
    """It is stored per-employer, not per-posting, so it survives a re-crawl and covers
    roles posted after the claim without anyone re-applying it."""
    with session_scope() as s:
        c = s.get(Company, "claimed")
        c.verified, c.response_sla_days = True, 3
        s.add(Job(
            id="claimed:new", company_id="claimed", title="Later Hire", location="Remote",
            remote_policy="remote", skills=["python"], role_family="engineering",
            source="ats_public_api", first_seen_at=NOW, posted_at=NOW, verified_at=NOW,
            apply_channel="https://x.test/new", content_hash="new",
        ))
        s.flush()
        rows = service.search_jobs(s, company="claimed", now=NOW, limit=10)
    assert len(rows) == 2
    assert {r["response_sla_days"] for r in rows} == {3}


def test_a_per_posting_value_still_wins(seeded):
    with session_scope() as s:
        s.get(Company, "claimed").response_sla_days = 7
        s.get(Job, "claimed:1").response_sla_days = 2
        s.flush()
        assert service.search_jobs(s, company="claimed", now=NOW)[0]["response_sla_days"] == 2


def test_withdrawing_a_claim_clears_it(seeded):
    with session_scope() as s:
        c = s.get(Company, "claimed")
        c.verified, c.response_sla_days, c.claimed_at = True, 7, NOW
    assert _sla("claimed") == 7
    with session_scope() as s:
        c = s.get(Company, "claimed")
        c.verified, c.response_sla_days, c.claimed_at = False, None, None
    assert _sla("claimed") is None


def test_claiming_cannot_touch_rank(seeded):
    """The red line: a claim buys a badge and a declaration, never a position."""
    import inspect

    from openhire import cli

    # Check what the code DOES, not what it says. Grepping for the words fails on the
    # command's own promise not to touch them — first in the docstring, then in the note it
    # prints to the operator. Assignments and calls are the thing that could actually move a
    # score, so those are what get asserted.
    import ast

    tree = ast.parse(inspect.getsource(cli.claim).lstrip())
    guarded = {"rank_score", "match_quality", "freshness", "ghost_score"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            assert node.attr not in guarded, f"claim assigns to {node.attr}"
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            assert node.id not in guarded, f"claim assigns to {node.id}"
        if isinstance(node, ast.Call):
            fn = node.func
            name = getattr(fn, "attr", None) or getattr(fn, "id", None)
            assert name not in guarded, f"claim calls {name}"


# --- durability: the claim has to survive the weekly rebuild ------------------
# CI rebuilds the index every Monday (`ohp seed` → `ohp ingest --all` →
# `ohp snapshot-build`) starting from the published snapshot. A claim recorded only in a
# maintainer's local database would never reach that, so the repo file is the source of
# truth and `ohp seed` re-applies it every run.

def test_claims_file_is_declarative_and_applied_by_seeding(seeded):
    import datetime as _dt

    from openhire.pipeline import seed_runner
    from openhire.seed import claims as claims_mod

    with session_scope() as s:
        # Absent from the file → withdrawn, even if the DB says otherwise.
        c = s.get(Company, "claimed")
        c.verified, c.response_sla_days, c.claimed_at = True, 9, NOW
        s.flush()
        seed_runner.apply_claims(s)
        c = s.get(Company, "claimed")
        assert (c.verified, c.response_sla_days, c.claimed_at) == (False, None, None)

    entry = claims_mod.Claim(
        company_id="claimed", claimed_on=_dt.date(2026, 9, 14),
        note="GitHub org membership", response_sla_days=5,
    )
    with session_scope() as s:
        original = list(claims_mod.CLAIMS)
        claims_mod.CLAIMS.append(entry)
        try:
            assert seed_runner.apply_claims(s) == 1
            c = s.get(Company, "claimed")
            assert c.verified is True and c.response_sla_days == 5
            assert c.claimed_at.date() == _dt.date(2026, 9, 14)
            # Idempotent — CI runs it weekly.
            assert seed_runner.apply_claims(s) == 1
        finally:
            claims_mod.CLAIMS[:] = original


def test_applying_claims_never_touches_ranking_inputs(seeded):
    import inspect

    from openhire.pipeline import seed_runner

    body = inspect.getsource(seed_runner.apply_claims)
    body = body.replace(seed_runner.apply_claims.__doc__ or "", "")
    for forbidden in ("rank_score", "match_quality", "freshness", "ghost_score", "verified_at"):
        assert forbidden not in body


def test_seeding_does_not_reset_an_unrelated_companys_fields(seeded):
    """`ohp seed` re-points employers at their current board; it must not be a reason a
    claim disappears, so the fields it writes are checked explicitly."""
    import inspect

    from openhire.pipeline import seed_runner

    src = inspect.getsource(seed_runner.seed_companies)
    assigned = {ln.split("=")[0].strip() for ln in src.splitlines()
                if ln.strip().startswith("company.") and "=" in ln}
    assert assigned == {
        "company.name", "company.ats_vendor", "company.ats_tenant", "company.careers_url",
        # 0.9.6: cleared only when the board itself changed, so ingest knows the next read
        # is the first of a board it has never seen (tests/test_retired_employers.py).
        "company.last_crawled_at",
        # 0.9.6: set at the same moment, the line between the old board's postings and the
        # new board's for relist detection (tests/test_partial_reads.py).
        "company.board_since",
    }


def test_company_info_reports_claim_status(seeded):
    """v0.1 shipped a `verified` field that was always false — a trust signal that could
    only ever mislead, so it was removed. It comes back only now that something real can
    set it."""
    with session_scope() as s:
        before = service.get_company_info(s, "claimed", now=NOW)
        assert before["claimed"] is False
        assert before["claimed_at"] is None and before["response_sla_days"] is None

        c = s.get(Company, "claimed")
        c.verified, c.response_sla_days, c.claimed_at = True, 7, NOW
        s.flush()
        after = service.get_company_info(s, "claimed", now=NOW)
    assert after["claimed"] is True
    assert after["response_sla_days"] == 7
    assert after["claimed_at"].startswith("2026-09-14")


# --- what a claimed employer may actually correct ----------------------------
# The template promised "correct listing status" from the start and nothing implemented it.
# These pin both halves: the employer can explain, and cannot touch the score.

def _claim(**kw):
    import datetime as _dt

    from openhire.seed.claims import Claim

    kw.setdefault("company_id", "claimed")
    kw.setdefault("claimed_on", _dt.date(2026, 9, 14))
    kw.setdefault("note", "GitHub org membership")
    return Claim(**kw)


def _with_claim(claim, fn):
    from openhire.seed import claims as mod

    original = list(mod.CLAIMS)
    mod.CLAIMS.append(claim)
    try:
        return fn()
    finally:
        mod.CLAIMS[:] = original


def test_no_claim_means_no_correction_key_at_all(seeded):
    with session_scope() as s:
        row = service.search_jobs(s, company="unclaimed", now=NOW)[0]
    assert "employer_correction" not in row


def test_claim_without_a_word_about_this_title_stays_silent(seeded):
    def go():
        with session_scope() as s:
            return service.search_jobs(s, company="claimed", now=NOW)[0]
    row = _with_claim(_claim(evergreen_titles=("Some Other Role",)), go)
    assert "employer_correction" not in row


def test_evergreen_explains_the_score_without_changing_it(seeded):
    def go():
        with session_scope() as s:
            return service.search_jobs(s, company="claimed", now=NOW)[0]
    before = go()
    row = _with_claim(_claim(evergreen_titles=("Engineer",)), go)
    assert row["employer_correction"]["status"] == "evergreen"
    assert row["employer_correction"]["note"]
    assert row["ghost_score"] == before["ghost_score"], "a claim must never move the score"
    assert row["rank_score"] == before["rank_score"], "nor the ranking"


def test_closed_is_surfaced_but_the_row_is_not_hidden(seeded):
    """The employer is authoritative about their own hiring; their ATS is authoritative
    about what it serves. We report both rather than resolving it for the reader."""
    def go():
        with session_scope() as s:
            return service.search_jobs(s, company="claimed", now=NOW)
    rows = _with_claim(_claim(closed_titles=("Engineer",)), go)
    assert len(rows) == 1
    assert rows[0]["employer_correction"]["status"] == "closed"


def test_requisition_date_semantics_is_carried_on_every_row(seeded):
    """The fairness case: an ATS reporting requisition-creation makes every role look old."""
    def go():
        with session_scope() as s:
            return service.search_jobs(s, company="claimed", now=NOW)[0]
    row = _with_claim(_claim(date_semantics="requisition_created"), go)
    assert row["employer_correction"]["date_semantics"] == "requisition_created"


def test_title_match_survives_a_delete_and_repost(seeded):
    """Titles are matched the way role_group is computed, so a declaration keeps working
    after the employer deletes the role and re-posts it under a new ATS id — which is
    exactly when they would otherwise have to re-file the claim."""
    from openhire.seed.claims import employer_correction

    for variant in ("Engineer", "  engineer  ", "ENGINEER", "Engineer\n"):
        out = _with_claim(_claim(evergreen_titles=(variant,)),
                          lambda: employer_correction("claimed", "Engineer"))
        assert out and out["status"] == "evergreen", variant


# --- authoring: a declaration that matches nothing must never be recorded quietly ---

def test_preview_refuses_a_title_that_matches_nothing_and_suggests_the_real_one(seeded):
    """The failure this prevents: the employer says "Engineer", the live posting is
    "Staff Engineer", the declaration matches nothing, and the employer believes they have
    been heard. Silence is the worst outcome available here."""
    with session_scope() as s:
        out = service.preview_claim_titles(s, "claimed", ["Engineer", "Enginer"])
    assert out["ok"] is False
    assert out["matched"] == {"Engineer": 1}
    assert out["unmatched"] == ["Enginer"]
    assert "Engineer" in out["did_you_mean"]["Enginer"]


def test_preview_is_ok_only_when_every_title_matches(seeded):
    with session_scope() as s:
        assert service.preview_claim_titles(s, "claimed", ["Engineer"])["ok"] is True


def test_preview_uses_the_same_normalisation_the_runtime_does(seeded):
    with session_scope() as s:
        for variant in ("engineer", "  ENGINEER  "):
            assert service.preview_claim_titles(s, "claimed", [variant])["ok"] is True, variant


def test_a_declaration_that_went_quiet_is_reported_not_ignored(seeded):
    """Titles are matched by text, so a correction dies the moment the employer renames the
    role. CI runs seeding weekly; this is what makes that death visible."""
    from openhire.pipeline.seed_runner import stale_claim_titles

    def go():
        with session_scope() as s:
            return stale_claim_titles(s)

    assert _with_claim(_claim(evergreen_titles=("Engineer",)), go) == {}
    stale = _with_claim(_claim(evergreen_titles=("Role We No Longer Have",)), go)
    assert stale == {"claimed": ["Role We No Longer Have"]}


def test_titles_match_exactly_never_by_containment_and_help_says_so(seeded):
    """Round 8 asked whether 系统工程师 would catch 系统工程师（主动安全）. It does not:
    both the runtime (employer_correction) and the preview compare normalised titles for
    equality; containment only feeds did_you_mean. The help text must state that."""
    from typer.testing import CliRunner

    from openhire.cli import app
    from openhire.seed.claims import employer_correction

    with session_scope() as s:
        s.add(Job(
            id="claimed:2", company_id="claimed", title="系统工程师（主动安全）", location="上海",
            remote_policy="onsite", skills=["python"], role_family="engineering",
            source="ats_public_api", first_seen_at=NOW, posted_at=NOW,
            verified_at=NOW, apply_channel="https://x.test/claimed/2", content_hash="c2",
        ))
        s.flush()
        pv = service.preview_claim_titles(s, "claimed", ["系统工程师"])
    assert pv["ok"] is False and pv["unmatched"] == ["系统工程师"]
    assert pv["did_you_mean"]["系统工程师"] == ["系统工程师（主动安全）"]
    assert _with_claim(_claim(closed_titles=("系统工程师",)),
                       lambda: employer_correction("claimed", "系统工程师（主动安全）")) is None

    res = CliRunner().invoke(app, ["claim", "--help"], env={"COLUMNS": "200"})
    assert res.exit_code == 0
    text = " ".join(res.stdout.split())
    assert "match EXACTLY" in text and "never by containment" in text
    assert "系统工程师（主动安全）" in text


def test_claim_command_verifies_titles_before_recording_anything(seeded):
    import inspect

    from openhire import cli

    src = inspect.getsource(cli.claim)
    assert "preview_claim_titles" in src
    assert "ERR_TITLE_NO_MATCH" in src
