"""The eight job-search commands (0.9.0, reports/161). They are skills in the repository, read
by the assistant on the user's machine. What is pinned here: the files on disk are what
scripts/build_skills.py writes (so the three shared blocks cannot drift), every one carries
the two rules, every tool and field they name exists, and the CV templates are self-contained."""
import asyncio
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
NAMES = ["job-setup", "job-scan", "job-check", "job-fit", "job-tailor", "job-track", "job-interview", "job-pay"]

_spec = importlib.util.spec_from_file_location("build_skills", ROOT / "scripts" / "build_skills.py")
build_skills = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_skills)

# Backticked snake_case words in the skills that are not tools: parameters and result fields.
NOT_TOOLS = {
    "job_id", "watch_id", "ats_job_id", "add_job_ids", "posted_within_days", "role_family", "title_exclude", "entry_level",
    "years_min", "years_max", "what_happens_next", "check_before_apply", "dates_in_words", "hosted_reset_note",
    "description_next_offset", "visa_quote", "pending_user",
}


def _text(name: str) -> str:
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def _tools() -> set[str]:
    from openhire.mcp_server import mcp
    return {t.name for t in asyncio.run(mcp.list_tools())}


def test_exactly_the_eight_commands_ship():
    assert sorted(p.name for p in (ROOT / "skills").iterdir() if p.is_dir()) == sorted(NAMES)
    assert list(build_skills.SKILLS) == NAMES


@pytest.mark.parametrize("name", NAMES)
def test_file_on_disk_is_what_the_generator_writes(name):
    assert _text(name) == build_skills.render(name), "edit scripts/build_skills.py, then run it"


@pytest.mark.parametrize("name", NAMES)
def test_frontmatter_is_valid_and_within_the_skill_standard(name):
    text = _text(name)
    assert text.startswith(f"---\nname: {name}\n")
    front = yaml.safe_load(text.split("---\n")[1])
    assert front["name"] == name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) and len(name) <= 64
    assert 80 <= len(front["description"]) <= 1024
    assert re.search(r"[一-鿿]", front["description"]), "a Chinese speaker's words must trigger it too"
    assert set(front) <= {"name", "description", "argument-hint"}


@pytest.mark.parametrize("name", NAMES)
def test_every_skill_carries_the_rules_and_the_way_in(name):
    from openhire import hosted
    text = _text(name)
    for block in (build_skills.BEFORE, build_skills.RULES, build_skills.FILES):
        assert block in text
    assert "Never pass the CV" in text and "never a verdict" in text
    assert f"{hosted.DEFAULT_PUBLIC_URL}/mcp" in text, "the hosted address in the skills must be the one the server answers on"
    assert "Do not put a web search in a tool's place" in text
    assert "—" not in text
    assert not re.search(r"\d+\.\d+\.\d+", text), "no version number in a skill: it would go stale"
    assert not re.search(r"\bstars?\b|点星|⭐", text), "skills never ask for a star (STAR the interview method is upper case)"


@pytest.mark.parametrize("name", NAMES)
def test_every_tool_named_in_a_skill_exists(name):
    tools = _tools()
    named = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", _text(name)))
    unknown = named - tools - NOT_TOOLS
    assert not unknown, f"{name} names {sorted(unknown)}: not a tool, and not a listed field"


def test_the_commands_between_them_use_the_tools_that_matter():
    named = set()
    for name in NAMES:
        named |= set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", _text(name)))
    for tool in ("search_jobs", "check_posting", "get_job", "check_employer", "watch_intent", "check_watches",
                 "manage_watch", "check_applications", "salary_benchmark", "read_board", "list_portals"):
        assert tool in named, tool


def test_watch_filters_named_in_setup_are_real():
    from openhire import service
    setup = _text("job-setup")
    line = next(ln for ln in setup.splitlines() if ln.startswith("4. Register the watch"))
    listed = line.split("filters from the answers (")[1].split(")")[0]
    keys = set(re.findall(r"`([a-z_]+)`", listed)) - {"ic", "management"}
    assert keys and keys <= set(service._WATCH_FILTER_KEYS), keys - set(service._WATCH_FILTER_KEYS)


def test_tailor_never_fabricates_and_never_sends():
    tailor = _text("job-tailor")
    assert "never fabricate" in tailor.lower() and "You never send it" in tailor
    assert "${CLAUDE_SKILL_DIR}/templates/cv-zh.html" in tailor and "${CLAUDE_SKILL_DIR}/templates/cv-en.html" in tailor


@pytest.mark.parametrize("name", ["cv-zh.html", "cv-en.html"])
def test_cv_templates_are_self_contained(name):
    page = (ROOT / "skills" / "job-tailor" / "templates" / name).read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>") and "{{" in page
    for banned in ("<script", "http://", "https://", "@import", "url(", "—"):
        assert banned not in page, f"{name} must make no request and carry no script: {banned}"
    assert "@page" in page and "@media print" in page
    assert "cv.md" in page, "the template tells the assistant where the content comes from"


def test_track_only_builds_the_dashboard_locally():
    track = _text("job-track")
    assert "uvx openhire dashboard" in track and "uploaded nowhere" in track
    assert "never whether the employer read" in track.lower() or "Never say the employer ignored" in track
