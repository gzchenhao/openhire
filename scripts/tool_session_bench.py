"""Run one fixed session of tool calls against a copy of an index, and compare two runs.

    python scripts/tool_session_bench.py run  <index.db> <out.json>
    python scripts/tool_session_bench.py diff <a.json> <b.json>

`run` starts the MCP server in this process on a COPY of <index.db> (the file given is never
opened for writing: the session registers watches and records applications), with the clock
fixed, makes 123 calls (searches of every kind, employers, posting cards, postings, watches,
pay, tracked applications, the dashboard) and prints, per call, the seconds it took and the
megabytes the process read from disk. The answers go to <out.json>.

`diff` says whether two such files hold the same answers, field for field. `watch_id` is left
out: the server draws it at random for every registration. Exit 1 when anything else differs.

What it is for: a change that is meant to make a query faster and nothing else. Run it on the
released code and on the new code (another checkout: put its src first on PYTHONPATH), then
diff. 0.9.8 (reports/169) is the worked example: 194,243 MB read and 99 s before, 2,018 MB and
20 s after, 112 of 112 answers identical (the session was 112 calls then; 0.9.9 added eleven,
reports/170). The megabytes are logical reads (`rchar` of /proc/self/io), so Linux only; they
do not depend on what the page cache already holds, which makes them the steadier of the two
numbers. On the hosted instance (512 MB of memory, a tenth of a core) they are what a search
costs.

`run` starts itself again with PYTHONHASHSEED=0 when it was started without: where two tags
fold to one spelling, which of them a suggestion quotes follows the order of a set, and two
runs must not differ by that.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

FP = "#a1b2c3-d4e5f6-a7b8c9-d0e1f2"
FIXED_NOW = dt.datetime(2026, 12, 8, 15, 0, tzinfo=dt.timezone.utc)


def _read_so_far() -> int:
    with open("/proc/self/io") as f:
        for line in f:
            if line.startswith("rchar"):
                return int(line.split()[1])
    return 0


def _payload(res):
    sc = res.structuredContent
    if isinstance(sc, dict) and set(sc.keys()) == {"result"}:
        return sc["result"]
    if sc is not None:
        return sc
    if not res.content:
        return None
    try:
        return json.loads(res.content[0].text)
    except ValueError:
        return res.content[0].text


def _calls(db: str) -> list[tuple[str, dict]]:
    con = sqlite3.connect(db)
    try:
        open_ids = [r[0] for r in con.execute("select id from jobs where delisted_at is null order by id")]
        closed_ids = [r[0] for r in con.execute("select id from jobs where delisted_at is not null order by id")]
        companies = [r[0] for r in con.execute("select id from companies order by id")][::12]
    finally:
        con.close()
    live = open_ids[::max(1, len(open_ids) // 14)][:14]       # spread over every employer
    dead = closed_ids[::max(1, len(closed_ids) // 6)][:6]
    calls = [
     ("search_jobs", {}),
     ("search_jobs", {"skills": ["python"]}),
     ("search_jobs", {"skills": ["感知"], "location": "上海"}),
     ("search_jobs", {"required_skills": ["python", "pytorch"], "limit": 50}),
     ("search_jobs", {"title": ["perception"], "envelope": True}),
     ("search_jobs", {"seniority": ["senior"], "skills": ["python"]}),
     ("search_jobs", {"entry_level": True, "envelope": True}),
     ("search_jobs", {"entry_level": True, "location": "北京", "limit": 50}),
     ("search_jobs", {"seniority": ["ic"], "title": ["机器人", "robot"], "limit": 40}),
     ("search_jobs", {"remote": True, "skills": ["rust"]}),
     ("search_jobs", {"remote_scope": "worldwide"}),
     ("search_jobs", {"remote_scope": "us", "skills": ["python"]}),
     ("search_jobs", {"company": "Anduril", "limit": 50}),
     ("search_jobs", {"company": "追觅", "offset": 40, "limit": 30}),
     ("search_jobs", {"sector": "embodied_ai", "posted_within_days": 14, "envelope": True}),
     ("search_jobs", {"min_salary": 200000, "currency": "USD", "require_stated_salary": True}),
     ("search_jobs", {"role_family": "hr", "location": "香港"}),
     ("search_jobs", {"role_family": "engineering", "title_exclude": ["manager"], "skills": ["c++"], "collapse_role_group": True}),
     ("search_jobs", {"title": ["openhire-no-such-title"], "seniority": ["director"], "location": "香港"}),
     ("search_jobs", {"title": ["中后台"], "sector": "finance"}),
     ("get_company_info", {"company_id": "Anduril"}),
     ("get_company_info", {"company_id": "追觅"}),
     ("get_company_info", {"company_id": "NVIDIA"}),
     ("get_company_info", {"company_id": "Momenta"}),
     ] + [("check_posting", {"job_id": j}) for j in live[:3] + dead[:2]] + [
     ("get_job", {"job_id": live[0]}),
     ("get_job", {"job_id": dead[0]}),
     ("watch_intent", {"fingerprint": FP, "filters": {"skills": ["python"], "location": "上海"}}),
     ("watch_intent", {"fingerprint": FP, "filters": {"entry_level": True, "sector": "embodied_ai"}}),
     ("watch_intent", {"fingerprint": FP, "filters": {"location": "United States"}}),
     ("check_watches", {"fingerprint": FP}),
     ("check_watches", {"fingerprint": FP}),
     ("manage_watch", {"fingerprint": FP, "action": "list"}),
     ("salary_benchmark", {"currency": "USD"}),
     ("salary_benchmark", {"currency": "USD", "seniority": ["senior"], "years_min": 3}),
     ("salary_benchmark", {"currency": "CNY", "title": ["算法"]}),
     ("check_applications", {"fingerprint": FP, "add_job_ids": live[:3] + dead[:2]}),
     ("check_applications", {"fingerprint": FP}),
     ("list_portals", {}),
     ("search_jobs", {"limit": 100, "offset": 300}),
     ("search_jobs", {"skills": ["python"], "limit": 100, "offset": 500}),
     ("search_jobs", {"company": "NVIDIA", "limit": 100}),
     ("search_jobs", {"location": "China", "limit": 100}),
     ("search_jobs", {"location": "Bay Area", "seniority": ["staff", "lead"], "limit": 100}),
     ("search_jobs", {"remote_scope": "country_locked", "limit": 100}),
     ("search_jobs", {"remote_scope": "unknown", "envelope": True}),
     ("search_jobs", {"sector": "autonomous_driving", "entry_level": True, "limit": 100, "envelope": True}),
     ("search_jobs", {"sector": "ai_infra", "seniority": ["management"], "limit": 100}),
     ("search_jobs", {"role_family": "research", "skills": ["pytorch", "jax"], "limit": 100}),
     ("search_jobs", {"role_family": "hr", "limit": 100}),
     ("search_jobs", {"title": ["产品经理", "product manager"], "posted_within_days": 30, "limit": 100}),
     ("search_jobs", {"min_salary": 150000, "limit": 100}),
     ("search_jobs", {"currency": "CNY", "limit": 100}),
     ("search_jobs", {"skills": ["zzz-no-such-skill"], "envelope": True}),
     ("search_jobs", {"skills": ["kubernets"], "location": "Mars"}),
     ("search_jobs", {"company": "no-such-employer-xyz"}),
     ("search_jobs", {"location": "APAC"}),
     ("search_jobs", {"collapse_role_group": True, "company": "Anduril", "limit": 100}),
     ("search_jobs", {"entry_level": True, "seniority": ["junior", "intern"], "limit": 100}),
     # A request that half matches, with and without the envelope: one skill the index tags,
     # one it does not, and one it tags only where the other filters do not look.
     ("search_jobs", {"skills": ["python", "kubernets"], "envelope": True}),
     ("search_jobs", {"skills": ["感知", "bev", "量子计算"], "limit": 5}),
     ("search_jobs", {"skills": ["python", "rust"], "location": "上海", "envelope": True}),
     ("search_jobs", {"required_skills": ["python", "zzz-no-such-skill"], "skills": ["pytorch"], "envelope": True}),
     ("search_jobs", {"skills": ["Computer-Vision", "computer_vision", ""], "limit": 30, "offset": 40}),
     # The entry-level count beside every other filter it has to respect.
     ("search_jobs", {"entry_level": True, "seniority": ["junior", "unknown"], "skills": ["python"], "envelope": True}),
     ("search_jobs", {"entry_level": True, "title": ["engineer", "工程师"], "title_exclude": ["senior", "资深"], "envelope": True}),
     ("search_jobs", {"entry_level": True, "remote_scope": "worldwide", "envelope": True}),
     ("search_jobs", {"entry_level": True, "role_family": "hr", "posted_within_days": 60, "envelope": True}),
     ("search_jobs", {"role_family": "hr", "title": ["hr", "招聘"], "title_exclude": ["BP"], "envelope": True}),
     ("search_jobs", {"role_family": "research", "title": ["perception", "感知"], "envelope": True}),
    ] + [("get_company_info", {"company_id": c}) for c in companies] \
      + [("check_posting", {"job_id": j}) for j in live + dead] \
      + [("get_job", {"job_id": j, "max_chars": 20000}) for j in live[:4] + dead[:2]] \
      + [("watch_intent", {"fingerprint": FP, "filters": {"company": "Anduril", "seniority": ["senior"]}}),
         ("check_watches", {"fingerprint": FP}),
         ("check_applications", {"fingerprint": FP, "add_job_ids": live[3:9] + dead[2:5]}),
         ("__dashboard__", {})]
    return calls


async def _session(out: str) -> None:
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    logging.disable(logging.CRITICAL)
    from openhire import __version__, dashboard, service
    from openhire.db.session import init_db, session_scope
    from openhire.mcp_server import mcp

    db = os.environ["OPENHIRE_DATABASE_URL"].split("///", 1)[1]
    calls = _calls(db)
    init_db()
    service._now = lambda now=None: now or FIXED_NOW      # one clock for every run
    print("code:", service.__file__)
    results, total_s, total_mb = [], 0.0, 0.0
    async with connect(mcp._mcp_server) as client:
        for name, args in calls:
            before, started = _read_so_far(), time.time()
            if name == "__dashboard__":
                with session_scope() as s:
                    answer, failed = dashboard.build(s, FP), False
            else:
                res = await client.call_tool(name, args)
                answer, failed = _payload(res), bool(getattr(res, "isError", False))
            took, read = time.time() - started, (_read_so_far() - before) / 1e6
            total_s += took
            total_mb += read
            print(f"{took:6.2f}s {read:8.1f} MB  {name} {json.dumps(args, ensure_ascii=False)[:90]}"
                  + ("  ERROR" if failed else ""))
            results.append({"tool": name, "args": args, "error": failed, "result": answer})
    print(f"TOTAL {total_s:.1f}s {total_mb:.0f} MB  {len(calls)} calls  version {__version__}")
    Path(out).write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str, sort_keys=True),
                         encoding="utf-8")


def run(index: str, out: str) -> int:
    work = Path(tempfile.mkdtemp(prefix="openhire-bench-"))
    try:
        copy = work / "openhire.db"
        shutil.copyfile(index, copy)
        # Before anything of openhire is imported: its config reads these once.
        os.environ["OPENHIRE_DATABASE_URL"] = f"sqlite+pysqlite:///{copy.as_posix()}"
        os.environ["OPENHIRE_HOME"] = str(work / "home")
        os.environ["OPENHIRE_NO_AUTO_BOOTSTRAP"] = "1"
        asyncio.run(_session(out))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


def _without_watch_ids(x):
    if isinstance(x, dict):
        return {k: _without_watch_ids(v) for k, v in x.items() if k != "watch_id"}
    if isinstance(x, list):
        return [_without_watch_ids(v) for v in x]
    return x


def diff(a_path: str, b_path: str) -> int:
    a = json.loads(Path(a_path).read_text(encoding="utf-8"))
    b = json.loads(Path(b_path).read_text(encoding="utf-8"))
    if [(x["tool"], x["args"]) for x in a] != [(x["tool"], x["args"]) for x in b]:
        print("the two files are not the same session (different calls)")
        return 1
    different = [
        i for i, (x, y) in enumerate(zip(a, b))
        if x["error"] != y["error"] or _without_watch_ids(x["result"]) != _without_watch_ids(y["result"])
    ]
    for i in different:
        print("DIFFERENT", i, a[i]["tool"], json.dumps(a[i]["args"], ensure_ascii=False)[:120])
    print(f"{len(a)} calls, {len(a) - len(different)} identical, {len(different)} different")
    return 1 if different else 0


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "run":
        if os.environ.get("PYTHONHASHSEED") != "0":
            os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})
        sys.exit(run(sys.argv[2], sys.argv[3]))
    if len(sys.argv) == 4 and sys.argv[1] == "diff":
        sys.exit(diff(sys.argv[2], sys.argv[3]))
    print(__doc__)
    sys.exit(2)
