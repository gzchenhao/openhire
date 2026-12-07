"""Start the server the hosted way on a snapshot, make the calls a client makes, and report the
most memory the process ever held.

Usage: python3 scripts/server_memory_check.py <snapshot.db.gz> [--limit-mb 300]

Exit 0 when every call answered and the peak stayed under the limit; 1 otherwise.

Why it exists: the hosted endpoint runs on a free instance with 512 MB. Until 0.9.3 every search
loaded the whole live index, descriptions included; the index grew week by week, and on the
2026-11-30 snapshot (52,405 rows, 355 MB) the first search took the server from 86 MB to a
466 MB peak. The process died in the middle of the deploy check for 0.9.2 (reports/163), and
nothing had measured it before. refresh-snapshot.yml runs this on each snapshot it builds, so
the next place that reads the whole index into memory shows up on the day the snapshot is
built, not on the day the host falls over.

Linux only (it reads /proc/<pid>/status). Standard library only, plus the installed `ohp`.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hosted_mcp_check as mcp  # noqa: E402

DEFAULT_LIMIT_MB = 300
READY_TIMEOUT_S = 600


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def memory_mb(pid: int) -> dict[str, int]:
    """{"peak": VmHWM, "now": VmRSS} in MB, from /proc."""
    out = {}
    with open(f"/proc/{pid}/status", encoding="utf-8") as f:
        for line in f:
            key, _, value = line.partition(":")
            if key in ("VmHWM", "VmRSS"):
                out["peak" if key == "VmHWM" else "now"] = int(value.split()[0]) // 1024
    return out


def calls(fingerprint: str) -> list[tuple[str, str, dict]]:
    """What a client does in a session, heaviest first where it matters: a watch (it counts
    what matches now), searches with and without a filter on the text, an empty search (it
    counts what each dropped filter would give), and the benchmark with a years filter."""
    return [
        ("watch_intent, nothing matches", "watch_intent",
         {"fingerprint": fingerprint, "filters": {"title": ["openhire-memory-check-no-such-title"]}}),
        ("check_watches", "check_watches", {"fingerprint": fingerprint}),
        ("search_jobs, no filter, with totals", "search_jobs", {"limit": 100, "envelope": True}),
        ("search_jobs skills", "search_jobs", {"skills": ["python"], "limit": 20}),
        ("search_jobs seniority", "search_jobs", {"seniority": ["senior"], "skills": ["python"], "limit": 20}),
        ("search_jobs remote_scope", "search_jobs", {"remote_scope": "worldwide", "limit": 20}),
        ("search_jobs, empty, relaxed", "search_jobs",
         {"title": ["openhire-memory-check-no-such-title"], "seniority": ["director"], "location": "香港"}),
        ("watch_intent, broad", "watch_intent", {"fingerprint": fingerprint, "filters": {"location": "United States"}}),
        ("check_watches, first pull of a broad watch", "check_watches", {"fingerprint": fingerprint}),
        ("salary_benchmark", "salary_benchmark", {"currency": "USD"}),
        ("salary_benchmark, by years", "salary_benchmark", {"currency": "USD", "seniority": ["senior"], "years_min": 3}),
        ("list_portals", "list_portals", {}),
    ]


def _healthz(base: str) -> dict:
    try:
        with urllib.request.urlopen(base + "/healthz", timeout=10) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:   # 503 while the index is empty, with the same body
        try:
            return json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return {}
    except (urllib.error.URLError, OSError, ValueError):
        return {}


def run(snapshot: Path, limit_mb: int, log=print) -> int:
    if not sys.platform.startswith("linux"):
        log("server_memory_check: needs /proc, so Linux only; nothing measured")
        return 0
    ohp = shutil.which("ohp") or str(Path(sys.executable).with_name("ohp"))
    home = Path(tempfile.mkdtemp(prefix="openhire-memory-check-"))
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items() if k != "OPENHIRE_DATABASE_URL"}
    env.update(OPENHIRE_HOME=str(home), OPENHIRE_HOSTED="1", OPENHIRE_SNAPSHOT_URL=snapshot.resolve().as_uri(),
               OPENHIRE_SNAPSHOT_MIRRORS="")
    server_log = open(home / "server.log", "w", encoding="utf-8")
    server = subprocess.Popen([ohp, "serve", "--transport", "streamable-http", "--host", "127.0.0.1",
                               "--port", str(port)], env=env, stdout=server_log, stderr=server_log)
    problems: list[str] = []
    peak = 0
    try:
        deadline = time.monotonic() + READY_TIMEOUT_S
        stats: dict = {}
        while time.monotonic() < deadline:
            if server.poll() is not None:
                problems.append(f"the server exited with status {server.returncode} before the index was ready")
                break
            stats = _healthz(base)
            if (stats.get("jobs") or 0) > 0:
                break
            time.sleep(1)
        else:
            problems.append(f"the index was not ready after {READY_TIMEOUT_S} s")
        if not problems:
            m = memory_mb(server.pid)
            log(f"snapshot: {stats.get('companies')} employers, {stats.get('jobs'):,} postings, "
                f"{snapshot.stat().st_size / 1e6:.1f} MB compressed")
            log(f"{'started, index installed':46s} peak {m['peak']:4d} MB  now {m['now']:4d} MB")
            for label, name, arguments in calls(f"#memory-check-{secrets.token_hex(4)}"):
                started = time.monotonic()
                try:
                    status, _ = mcp._call(f"{base}/mcp", 7, name, arguments)
                except Exception as e:  # noqa: BLE001  a timeout or a dropped connection
                    status = f"{type(e).__name__}: {e}"
                took = time.monotonic() - started
                if server.poll() is not None:
                    problems.append(f"{label}: the server exited with status {server.returncode}")
                    break
                m = memory_mb(server.pid)
                log(f"{label:46s} peak {m['peak']:4d} MB  now {m['now']:4d} MB  {took:5.1f} s")
                if status != 200:
                    problems.append(f"{label}: {status}")
            if server.poll() is None:
                peak = memory_mb(server.pid)["peak"]
    finally:
        server.terminate()
        try:
            server.wait(15)
        except subprocess.TimeoutExpired:
            server.kill()
        server_log.close()
        if problems:
            log("--- server log (tail) ---")
            log((home / "server.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        shutil.rmtree(home, ignore_errors=True)
    if not problems and peak > limit_mb:
        problems.append(f"peak memory {peak} MB is over the limit of {limit_mb} MB (the hosted instance has 512 MB)")
    for p in problems:
        log(f"FAIL: {p}")
    if not problems:
        log(f"ok: peak {peak} MB, limit {limit_mb} MB")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("snapshot", type=Path, help="a snapshot built by `ohp snapshot-build` (.db.gz)")
    ap.add_argument("--limit-mb", type=int, default=DEFAULT_LIMIT_MB)
    args = ap.parse_args(argv)
    if not args.snapshot.exists():
        print(f"no such file: {args.snapshot}")
        return 2
    return run(args.snapshot, args.limit_mb)


if __name__ == "__main__":
    sys.exit(main())
