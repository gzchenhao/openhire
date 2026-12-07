"""scripts/server_memory_check.py: the weekly measure of how much memory a hosted start holds.

The hosted instance has 512 MB, and until 0.9.3 nothing measured what a search costs on the
real index (reports/163). The weekly snapshot workflow now runs this script on the snapshot it
builds. Here: it runs end to end on a small snapshot, passes under a generous limit, fails under
an impossible one, and the workflow still calls it after the snapshot is published."""
import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from openhire.db.models import Base, Company, Job
from openhire.pipeline.snapshot import build_snapshot

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("server_memory_check", ROOT / "scripts" / "server_memory_check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

NOW = dt.datetime.now(dt.timezone.utc)
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("memcheck")
    eng = create_engine(f"sqlite+pysqlite:///{d / 'src.db'}", future=True)
    Base.metadata.create_all(eng)
    with Session(eng, future=True) as s:
        s.add(Company(id="acme", name="Acme", ats_vendor="greenhouse", ats_tenant="acme", last_crawled_at=NOW))
        for i in range(40):
            posted = NOW - dt.timedelta(days=i)
            s.add(Job(id=f"acme:{i}", company_id="acme", title="Senior Perception Engineer",
                      description_raw="5+ years of experience. " * 40, skills=["python"], remote_policy="onsite",
                      location="San Jose, United States", first_seen_at=posted, verified_at=NOW, posted_at=posted,
                      source="ats_public_api", content_hash=f"h{i}", ghost_score=0.0, salary_min=150000,
                      salary_max=200000, salary_currency="USD",
                      apply_channel=f"https://job-boards.greenhouse.io/acme/jobs/{i}"))
        s.commit()
    eng.dispose()
    out = d / "openhire-index.db.gz"
    build_snapshot(str(d / "src.db"), str(out))
    return out


@linux_only
def test_it_measures_a_hosted_start_and_passes_under_the_limit(snapshot):
    lines: list[str] = []
    assert check.run(snapshot, limit_mb=2000, log=lines.append) == 0, "\n".join(lines)
    text = "\n".join(lines)
    assert "1 employers, 40 postings" in text and lines[-1].startswith("ok: peak ")
    # Every call of the session was made and measured.
    assert all(any(line.startswith(label) for line in lines) for label, _, _ in check.calls("#x"))


@linux_only
def test_it_fails_when_the_process_held_more_than_the_limit(snapshot):
    lines: list[str] = []
    assert check.run(snapshot, limit_mb=1, log=lines.append) == 1
    assert lines[-1].startswith("FAIL: peak memory ") and "over the limit of 1 MB" in lines[-1]


def test_the_session_it_plays_covers_what_reads_the_whole_live_set():
    names = [name for _, name, _ in check.calls("#x")]
    assert {"watch_intent", "check_watches", "search_jobs", "salary_benchmark"} <= set(names)
    args = [a for _, name, a in check.calls("#x") if name == "search_jobs"]
    assert any(a.get("envelope") for a in args) and any(a.get("seniority") for a in args)


def test_a_missing_snapshot_is_said_plainly(capsys):
    assert check.main(["/no/such/file.db.gz"]) == 2
    assert "no such file" in capsys.readouterr().out


def test_the_weekly_snapshot_workflow_runs_it_after_publishing():
    text = (ROOT / ".github" / "workflows" / "refresh-snapshot.yml").read_text(encoding="utf-8")
    assert "python scripts/server_memory_check.py" in text and "--limit-mb 300" in text
    assert text.index("gh release upload") < text.index("scripts/server_memory_check.py")
