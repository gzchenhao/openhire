"""Ask a hosted OpenHire endpoint what every MCP client asks first: initialize, then tools/list,
then one watch_intent / check_watches round trip.

Usage: python3 scripts/hosted_mcp_check.py <base-url> [expected-version] [--timings]

Exit 0 when initialize and tools/list answer 200 with the server's own name (and the
expected version, if given), the tool list carries search_jobs, and a throwaway watch can be
registered and pulled back; 1 otherwise. deploy-hosted.yml runs it after each deploy and in
the daily check, because /healthz can be green while /mcp refuses every client: 0.8.15 on
Render answered 421 Misdirected Request to all of them (2026-10-20), and until 0.8.29 every
watch_intent on the host failed because the bootstrapped index had no watches table
(reports/098). Standard library only, so it runs on a bare runner.

With --timings it also asks two searches and prints how long each took (see `timings`).
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

PROTOCOL = "2025-06-18"


def _post(url: str, payload: dict, protocol: str | None = None, timeout: float = 90) -> tuple[int, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "User-Agent": "openhire-deploy-check"}
    if protocol:
        headers["MCP-Protocol-Version"] = protocol
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _message(body: str) -> dict:
    """The JSON-RPC message in a plain JSON body or in the data lines of an SSE body."""
    text = body.strip()
    if text.startswith("{"):
        return json.loads(text)
    data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
    return json.loads("".join(data)) if data else {}


def check(base: str, expected_version: str | None = None) -> list[str]:
    """Problems found; empty when the endpoint answers like an MCP server should."""
    url = base.rstrip("/") + "/mcp"
    status, body = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "openhire-deploy-check", "version": "1"}}})
    if status != 200:
        return [f"initialize: HTTP {status} {body[:200]!r}"]
    info = (_message(body).get("result") or {}).get("serverInfo") or {}
    problems = []
    if info.get("name") != "openhire":
        problems.append(f"initialize: unexpected serverInfo {info!r}")
    if expected_version and info.get("version") != expected_version:
        problems.append(f"initialize: version {info.get('version')!r}, expected {expected_version!r}")
    status, body = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, PROTOCOL)
    if status != 200:
        return problems + [f"tools/list: HTTP {status} {body[:200]!r}"]
    tools = [t.get("name") for t in (_message(body).get("result") or {}).get("tools") or []]
    if "search_jobs" not in tools:
        problems.append(f"tools/list: search_jobs missing from {tools!r}")
    else:
        print(f"{url}: openhire {info.get('version')} answers initialize and tools/list ({len(tools)} tools)")
    problems += _watch_round_trip(url)
    return problems


# What a server that stopped in the middle of a call looks like from outside: the stream was
# opened (HTTP 200) and nothing came through it. The 0.9.2 deploy check printed only "not
# returned in 'None'" for it (run 47847697992); the raw answer is kept so the log says which.
NO_RESULT = "no result in the answer"


def _call(url: str, id_: int, name: str, arguments: dict, timeout: float | None = None) -> tuple[int, dict | None]:
    """tools/call, with the tool's own result dict (structuredContent, or the JSON text).
    A 200 that carries no result dict leaves its raw body in `_call.raw[name]`."""
    payload = {"jsonrpc": "2.0", "id": id_, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    status, body = _post(url, payload, PROTOCOL) if timeout is None else _post(url, payload, PROTOCOL, timeout)
    _call.raw[name] = body[:300]
    if status != 200:
        return status, None
    try:
        result = _message(body).get("result") or {}
    except (json.JSONDecodeError, AttributeError):
        result = {}
    payload = result.get("structuredContent")
    if payload is None:
        texts = [c.get("text") for c in result.get("content") or [] if c.get("type") == "text"]
        try:
            payload = json.loads(texts[0]) if texts else None
        except (json.JSONDecodeError, TypeError):
            payload = None
    return status, payload if isinstance(payload, dict) else None


_call.raw = {}


def _find(payload: dict | None, key: str):
    """The first value under `key` at any depth: FastMCP may wrap a dict result once."""
    if not isinstance(payload, dict):
        return None
    if key in payload:
        return payload[key]
    for v in payload.values():
        if isinstance(v, dict):
            found = _find(v, key)
            if found is not None:
                return found
    return None


def _watch_round_trip(url: str) -> list[str]:
    """Register a throwaway watch and pull it back: proves the user-state tables exist.

    A hosted instance bootstraps from the public snapshot on every cold start, and that
    snapshot carries no `watches` table; until 0.8.29 nothing created it after the download,
    so every watch_intent on the host failed with "no such table: watches" while /healthz
    and tools/list stayed green (reports/098). The filter matches no posting on purpose, so
    the check costs one small row, under a fingerprint nobody else uses."""
    import secrets

    fp = f"#deploy-check-{secrets.token_hex(4)}"
    status, reg = _call(url, 3, "watch_intent", {"fingerprint": fp, "filters": {"title": ["openhire-deploy-check-no-such-title"]}})
    if status != 200:
        return [f"watch_intent: HTTP {status}"]
    if reg is None:
        return [f"watch_intent: {NO_RESULT} (HTTP 200, body {_call.raw.get('watch_intent')!r})"]
    watch_id = _find(reg, "watch_id")
    if not (isinstance(watch_id, str) and watch_id.startswith("w_")):
        return [f"watch_intent: no watch_id in {str(reg)[:300]!r} (is the watches table missing after bootstrap?)"]
    status, pulled = _call(url, 4, "check_watches", {"fingerprint": fp})
    if status != 200:
        return [f"check_watches: HTTP {status}"]
    if pulled is None:
        return [f"check_watches: {NO_RESULT} (HTTP 200, body {_call.raw.get('check_watches')!r})"]
    ids = [r.get("watch_id") for r in (_find(pulled, "results") or []) if isinstance(r, dict)]
    if watch_id not in ids:
        return [f"check_watches: {watch_id} not returned in {str(pulled)[:300]!r}"]
    print(f"{url}: watch_intent and check_watches round trip ok ({watch_id})")
    return []


# How long a search takes on the real host. Nothing else can say: the host has a tenth of a
# core, and the sessions that write this code cannot reach it, so a number measured anywhere
# else is a guess (the memory limit went unmeasured the same way until it was hit,
# reports/163). The first is a search that reads no description. The second filters on what
# a posting's text says (pipeline/text_rules.py): seconds when the snapshot carries stored
# answers for the running rules, minutes when it does not (reports/164). Asked only with
# --timings, because on a host in that second state the search keeps its one tenth of a core
# busy long after this script has stopped waiting. The third names no filter at all: every
# live posting is scored, which is the least any search costs. The fourth is the page an
# assistant asks for when it names no limit: twenty postings read whole, each with what its
# text says (reports/170). The first two stay first, so their numbers compare with every
# earlier run.
TIMED_SEARCHES = (
    ("by skill", {"skills": ["python"], "limit": 5, "envelope": True}),
    ("entry level", {"entry_level": True, "limit": 5, "envelope": True}),
    ("no filter", {"limit": 5, "envelope": True}),
    ("by title, a page of 20", {"title": ["engineer"], "envelope": True}),
)


def timings(base: str, timeout_s: float = 180.0) -> list[str]:
    """One line per timed search: how long the answer took and how many postings matched, or
    that none came within `timeout_s`. Evidence for the log, never a reason to fail."""
    import time

    url = base.rstrip("/") + "/mcp"
    lines = []
    for n, (label, arguments) in enumerate(TIMED_SEARCHES):
        started = time.monotonic()
        try:
            status, payload = _call(url, 10 + n, "search_jobs", arguments, timeout_s)
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            lines.append(f"{url}: search_jobs ({label}): no answer within {time.monotonic() - started:.0f} s ({type(e).__name__})")
            continue
        took = time.monotonic() - started
        if status != 200 or payload is None:
            lines.append(f"{url}: search_jobs ({label}): HTTP {status} after {took:.1f} s, body {_call.raw.get('search_jobs')!r}")
        else:
            lines.append(f"{url}: search_jobs ({label}) answered in {took:.1f} s, {_find(payload, 'matched')} postings match")
    lines.append(hk_registry_line(url, timeout_s))
    return lines


def hk_registry_line(url: str, timeout_s: float = 180.0) -> str:
    """Can the host reach the .hk registry's whois (port 43)? One check_employer call on the
    registry's own domain; the line says what the domain_age item answered (reports/174).
    Evidence for the log, never a reason to fail."""
    try:
        status, payload = _call(url, 30, "check_employer", {"domain": "hkirc.hk"}, timeout_s)
    except (TimeoutError, urllib.error.URLError, OSError) as e:
        return f"{url}: check_employer (hkirc.hk): no answer ({type(e).__name__})"
    checks = _find(payload, "checks") if payload is not None else None
    item = next((c for c in checks or [] if isinstance(c, dict) and c.get("id") == "domain_age"), None)
    if status != 200 or item is None:
        return f"{url}: check_employer (hkirc.hk): HTTP {status}, no domain_age item"
    return (f"{url}: check_employer (hkirc.hk) domain_age: status {item.get('status')}, reason {item.get('reason')}, "
            f"registered {item.get('registered')}, source {item.get('source')}")


def wait_ready(base: str, timeout_s: float = 240.0) -> None:
    """Wait until /healthz reports a non-empty index. A free Render instance that was asleep
    downloads the snapshot on wake; checking /mcp in that window answered 503 once
    (run 42205329596, 2026-11-06) and read as an outage."""
    import time

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base.rstrip("/") + "/healthz", timeout=30) as r:
                body = json.loads(r.read().decode("utf-8", "replace") or "{}")
            if body.get("status") == "ok" or (body.get("jobs") or 0) > 0:
                return
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(10)


def main(argv: list[str]) -> int:
    want_timings = "--timings" in argv
    argv = [a for a in argv if a != "--timings"]
    if len(argv) < 2:
        print(__doc__.strip().splitlines()[3])
        return 2
    wait_ready(argv[1])
    problems = check(argv[1], argv[2] if len(argv) > 2 else None)
    if any(" HTTP 5" in p or NO_RESULT in p for p in problems):
        # One retry for a 5xx or a call the server did not finish: the instance can restart
        # between calls (snapshot swap). A server that stops on every such call fails again.
        import time
        time.sleep(30)
        wait_ready(argv[1])
        problems = check(argv[1], argv[2] if len(argv) > 2 else None)
    for p in problems:
        print(p)
    if want_timings and not problems:
        for line in timings(argv[1]):
            print(line)
    try:
        # The anonymous copy counts (docs/PRIVACY.md section 3), printed so they outlive the
        # free host's restarts in the Actions log. Never a reason to fail the check.
        with urllib.request.urlopen(argv[1].rstrip("/") + "/c/counts", timeout=30) as r:
            print("copy counts:", r.read().decode("utf-8")[:2000])
    except Exception as e:  # noqa: BLE001
        print(f"copy counts: not read ({e})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
