"""A scan decodes what it keeps, once (0.9.9).

0.9.8 made a search read an index of the live postings instead of the whole file, and on the
hosted endpoint a search by skill went from 12 to 14 seconds to 4 to 5 (reports/169). What
was left was arithmetic on a tenth of a processor core: every live row had its tag list
parsed and its three dates built before the filter looked at it, a search for entry-level
roles went over the live rows a second time to count the ones that say nothing either way,
and a search by skill read every different tag list again to tell which requested words the
index does not have.

What is pinned here: the answers are the ones the slow way gives (worked out in this file
from the postings themselves, with the public functions), and the work is done once: a tag
list is decoded once per different list, a date is built only when asked for, a stored text
rule is decoded once per different answer, the entry-level count comes out of the same scan,
and a skill the search met on a live row is not looked up in the vocabulary again.
"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from openhire import service
from openhire.db import migrate
from openhire.db.models import Base, Company, Job
from openhire.pipeline import text_rules
from openhire.pipeline.ranking import expand_skill, freshness, match_quality, normalize_skill, rank_score

NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)

# (title, what the text says, tags): the combinations a filter has to tell apart.
KINDS = [
    ("Python Engineer", "New graduates welcome.", ["Python", "py-torch"]),          # the title names the skill
    ("Perception Engineer", "Build things with us.", ["python", "PyTorch"]),        # only the tags do
    ("Senior Perception Engineer", "We need 5+ years of experience.", ["python", "PyTorch"]),
    ("Engineering Manager", "Lead a team.", ["python", "PyTorch"]),                 # says nothing about graduates
    ("Software Engineer Intern", "Summer internship.", ["c++"]),
    ("Recruiter", "Hire people.", ["", "sourcing"]),                               # a blank tag
    ("Robotics Engineer", "Build things with us.", ["computer_vision", "ROS"]),
    ("Staff Engineer", "New graduates welcome.", None),                             # no tags at all
]
ROWS = 240


def _job(i: int) -> Job:
    title, says, tags = KINDS[i % len(KINDS)]
    posted = None if i % 11 == 0 else NOW - dt.timedelta(days=i % 200, seconds=i * 37, microseconds=i)
    seen = NOW - dt.timedelta(days=i % 90, hours=3)
    return Job(
        id=f"acme:{i}", company_id="acme", title=title, description_raw=f"row {i}. {says} " + "x" * 600,
        skills=tags, remote_policy="onsite", location=("上海", "Mountain View, CA")[i % 2],
        first_seen_at=seen, posted_at=posted,
        # A third of the rows were last returned long ago: not delisted, and no longer live.
        verified_at=NOW - dt.timedelta(days=45 if i % 3 == 2 else 0, minutes=i),
        delisted_at=NOW - dt.timedelta(days=3) if i % 10 == 9 else None,
        source="ats_public_api", content_hash=f"h{i}", ghost_score=0.1, relist_count=0,
        role_family="engineering" if i % 5 else None,
        apply_channel=f"https://job-boards.greenhouse.io/acme/jobs/{i}",
    )


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    eng = create_engine(f"sqlite+pysqlite:///{tmp_path_factory.mktemp('once') / 'index.db'}", future=True)
    Base.metadata.create_all(eng)
    with Session(eng, future=True) as s:
        s.add(Company(id="acme", name="Acme", ats_vendor="greenhouse", ats_tenant="acme", last_crawled_at=NOW))
        s.add_all([_job(i) for i in range(ROWS)])
        # One skill only a row that is no longer live carries, one only a delisted row does.
        stale = next(j for j in s.new if isinstance(j, Job) and j.id == "acme:2")
        gone = next(j for j in s.new if isinstance(j, Job) and j.id == "acme:9")
        stale.skills, gone.skills = ["fortran"], ["cobol"]
        s.commit()
        # Two rows in three carry today's stored answers; the rest are read from their text.
        for job in s.scalars(select(Job)):
            if int(job.id.split(":")[1]) % 3:
                text_rules.stamp(job)
        s.commit()
    migrate.ensure_indexes(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    with Session(engine, future=True) as s:
        yield s


def _live(db) -> list[Job]:
    return list(db.scalars(select(Job).where(service.live_clause(service.verified_cutoff(db)))))


def _scanned(db, skills=None, **filters) -> dict[str, float]:
    return {row.id: score for row, score in service._scan_matches(db, skills, None, None, None, NOW, **filters)}


def _the_slow_way(db, skills=None, required=None) -> dict[str, float]:
    """What a scan answers for a skill filter, from the postings themselves."""
    asked = list(skills or []) or list(required or [])
    out = {}
    for job in _live(db):
        have = {normalize_skill(t) for t in (job.skills or [])}
        if skills and not any(expand_skill(x) & have for x in skills if x):
            continue
        if required and not all(expand_skill(x) & have for x in required if x):
            continue
        anchor = job.posted_at or job.first_seen_at or job.verified_at
        out[job.id] = rank_score(match_quality(asked, job.skills, job.title) if asked else 1.0, freshness(anchor, NOW))
    return out


def _reads(engine, run) -> list[str]:
    """Every SELECT on `jobs` that `run` makes."""
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if "FROM jobs" in statement and statement.lstrip().upper().startswith("SELECT"):
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return seen


# --- the answers are the slow way's ---------------------------------------------------------

@pytest.mark.parametrize("skills, required", [
    (["python"], None), (["pytorch"], None), (["PyTorch", "c++"], None), (None, ["python", "py_torch"]),
    (["computer vision"], None), (["python"], ["pytorch"]), (["sourcing", " "], None), (["no-such-skill"], None),
    (None, None),
])
def test_a_skill_search_scores_each_row_as_its_own_tags_and_title_say(db, skills, required):
    """Asked twice, and after other requests have filled what the scan remembers: the score of
    a row depends on the request, its tags and its title, and on nothing kept from before."""
    want = _the_slow_way(db, skills, required)
    assert want or skills == ["no-such-skill"]
    for _ in range(2):
        assert _scanned(db, skills, required_skills=required) == want
    if skills == ["python"]:
        # The same tags under two titles: named in the title scores more than tagged only.
        by_title = {j.title: want[j.id] for j in _live(db) if j.id in want and (j.posted_at or NOW).date() == NOW.date()}
        assert len(set(want.values())) > 1 and by_title


def test_a_scan_row_is_the_posting_s_own_columns(db):
    postings = {j.id: j for j in _live(db)}
    rows = [row for row, _ in service._scan_matches(db, None, None, None, None, NOW)]
    assert len(rows) == len(postings) and any(j.posted_at is None for j in postings.values())
    for row in rows:
        job = postings[row.id]
        for name in ("company_id", "title", "location", "remote_policy", "role_family"):
            assert getattr(row, name) == getattr(job, name)
        for name in ("posted_at", "first_seen_at", "verified_at"):
            got, want = getattr(row, name), getattr(job, name)
            assert got == want and (got is None or got.tzinfo is not None), (row.id, name, got, want)
            assert getattr(row, name) is got          # built once, then kept
    assert not hasattr(rows[0], "text") and "description_raw" not in rows[0]._fields


def test_ranking_builds_one_date_a_row_not_three(db, monkeypatch):
    built = []
    real = service._stored_time

    def counting(session):
        convert = real(session)
        return lambda value: built.append(value) or convert(value)

    monkeypatch.setattr(service, "_stored_time", counting)
    rows = [row for row, _ in service._scan_matches(db, None, None, None, None, NOW)]
    undated = sum(1 for row in rows if row.posted_at is None)
    assert undated and len(built) == len(rows)    # one date a row: the posting date, or the next one when there is none
    built.clear()
    kept = [row for row, _ in service._scan_matches(db, ["c++"], None, None, None, NOW)]
    assert 0 < len(kept) < len(rows) and len(built) <= 2 * len(kept)   # nothing built for a row the filter drops


def test_a_tag_list_is_decoded_once_per_different_list(db, monkeypatch):
    decoded = []
    real = service._tag_sets
    monkeypatch.setattr(service, "_tag_sets", lambda tags: decoded.append(tags) or real(tags))
    service._tags_stored.cache_clear()
    live = _live(db)
    different = {tuple(j.skills or ()) for j in live}
    assert len(live) > 10 * len(different)
    first = _scanned(db, ["python"])
    assert first and len(decoded) == len(different)
    assert _scanned(db, ["pytorch"]) and _scanned(db, ["python"]) == first and len(decoded) == len(different)


def test_a_stored_answer_is_decoded_once_per_different_answer():
    version = text_rules.RULES_VERSION
    one = text_rules.encode({"level": "senior", "min_years": 3, "hire_track": None, "entry": False}, "A", "x")
    two = text_rules.encode({"level": "senior", "min_years": 3, "hire_track": None, "entry": False}, "B", "y")
    assert one != two and text_rules.answers(version, one) is text_rules.answers(version, two)
    with pytest.raises(TypeError):
        text_rules.answers(version, one)["level"] = "junior"     # shared between rows: read-only
    odd = [one, one.replace('"min_years":3', '"min_years":2.5'), '{"h":"abc","level":"x"}', "not json", "", None,
           '{"h":"ab\\"c","level":"senior","min_years":3,"hire_track":null,"entry":false}', '{"h":"abc",}', one + " trailing",
           '{"level":"senior","min_years":3,"hire_track":null,"entry":false,"h":"abc"}', "[1,2]",
           '{"h":"zz\\",\\"level\\":\\"director","level":"junior","min_years":1,"hire_track":"campus","entry":true}']
    for stored in odd:
        whole, quick = text_rules.cached(version, stored), text_rules.answers(version, stored)
        assert (whole is None) == (quick is None), stored
        if whole is not None:
            assert dict(quick) == {k: whole[k] for k in text_rules.FIELDS}, stored
    assert text_rules.answers("0123456789ab", one) is None and text_rules.answers(None, one) is None


# --- counted on the way ---------------------------------------------------------------------

@pytest.mark.parametrize("filters", [
    {}, {"skills": ["python"]}, {"seniority": ["junior", "unknown", "manager"]}, {"title": ["engineer"]},
    {"title_exclude": ["senior"], "location": "上海"}, {"role_family": "engineering"},
])
def test_the_entry_level_count_comes_out_of_the_same_scan(engine, db, filters):
    total: dict = {}
    reads = _reads(engine, lambda: service.search_jobs(db, limit=5, now=NOW, entry_level=True, total_out=total, **filters))
    scans = [s for s in reads if "text_rules" in s and "jobs.rowid" in s]
    assert len(scans) == 1, reads
    skills = filters.get("skills")
    rest = {k: v for k, v in filters.items() if k != "skills"}
    matched, _ = service._count_matches(db, skills, None, None, None, NOW, entry_level=True, **rest)
    _, unstated = service._count_matches(db, skills, None, None, None, NOW, entry_level=False,
                                         also=lambda rules: rules["entry"] is None, **rest)
    assert total == {"matched": matched, "entry_level_unstated": unstated}
    if not filters:
        # A manager's posting that says nothing either way is counted although its title alone
        # keeps it out of the entry-level results.
        managers = sum(1 for j in _live(db) if j.title == "Engineering Manager")
        assert managers and unstated >= managers and matched


def test_a_search_without_the_entry_level_filter_counts_nothing_extra(db):
    total: dict = {}
    service.search_jobs(db, limit=5, now=NOW, title=["engineer"], total_out=total)
    assert set(total) == {"matched"}


def test_a_skill_the_search_met_is_not_looked_up_again(engine, db):
    seen: set = set()
    service.search_jobs(db, skills=["PyTorch", "kubernets", "fortran", "cobol", " "], limit=5, now=NOW, skills_seen=seen)
    # fortran is on a row that is no longer live, cobol on a delisted one, and the blank tag of
    # a live row is not a skill: none of the three was "met".
    assert seen == {"PyTorch"}
    assert _reads(engine, lambda: service.skill_diagnostics(db, ["PyTorch"], None, known=seen)) == []
    for skills, required in ((["PyTorch", "kubernets", "fortran", "cobol", " "], None), (["python"], ["pytorc"]), (["PyTorch"], None)):
        plain = service.skill_diagnostics(db, skills, required)
        assert service.skill_diagnostics(db, skills, required, known=seen) == plain
        assert service.skill_diagnostics(db, skills, required, known=set()) == plain
    unknown, _ = service.skill_diagnostics(db, ["PyTorch", "kubernets", "fortran", "cobol", " "], None, known=seen)
    assert sorted(unknown) == [" ", "cobol", "kubernets"]


def test_a_search_that_filters_elsewhere_still_checks_the_whole_vocabulary(db):
    """sourcing is tagged in the index, only not in the one city this search looks at: the
    search did not meet it, and it is still not an unknown word."""
    assert {j.location for j in _live(db) if "sourcing" in (j.skills or [])} == {"Mountain View, CA"}
    seen: set = set()
    assert service.search_jobs(db, skills=["c++", "sourcing"], location="上海", limit=5, now=NOW, skills_seen=seen)
    assert seen == {"c++"}
    assert service.skill_diagnostics(db, ["c++", "sourcing"], None, known=seen) == ([], {})


# --- the patterns of a search are built once -------------------------------------------------

def test_a_title_search_builds_its_patterns_once(db, monkeypatch):
    built = []
    real = service._title_pattern
    monkeypatch.setattr(service, "_title_pattern", lambda alias: built.append(alias) or real(alias))
    got = _scanned(db, title=["engineer", "招聘"], title_exclude=["Senior", " intern "])
    assert 0 < len(built) < 40          # the aliases of two terms, not a set of them for every row
    want = {j.id for j in _live(db)
            if service.title_matches(j.title, ["engineer", "招聘"]) and not service.title_excluded(j.title, ["Senior", " intern "])}
    assert set(got) == want and want
