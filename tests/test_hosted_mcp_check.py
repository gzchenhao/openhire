"""scripts/hosted_mcp_check.py: what the deploy and the daily job ask the hosted /mcp.

The 0.9.2 deploy (run 47847697992) went red on `check_watches: w_60ce not returned in 'None'`:
the server process had stopped in the middle of the call (out of memory, see
tests/test_scan_memory.py), so the stream opened with HTTP 200 and carried nothing. The log did
not say so. An unfinished call now leaves its raw answer in the message and is asked once more,
like a 5xx; a server that stops on every such call still fails."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hosted_mcp_check", ROOT / "scripts" / "hosted_mcp_check.py")
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)


def _sse(result: dict) -> str:
    return "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}) + "\n\n"


def _tool(payload: dict) -> str:
    return _sse({"content": [{"type": "text", "text": json.dumps(payload)}]})


def _server(check_watches_answers: list):
    """A fake /mcp. `check_watches_answers` are consumed one per call: a str is the raw 200
    body, an int an HTTP status; the last one repeats. None means: answer properly."""
    state = {"watch_id": None, "calls": []}

    def post(url, payload, protocol=None):
        method = payload["method"]
        name = (payload.get("params") or {}).get("name")
        state["calls"].append(name or method)
        if method == "initialize":
            return 200, _sse({"serverInfo": {"name": "openhire", "version": "9.9.9"}})
        if method == "tools/list":
            return 200, _sse({"tools": [{"name": "search_jobs"}, {"name": "watch_intent"}]})
        if name == "watch_intent":
            state["watch_id"] = "w_60ce"
            return 200, _tool({"watch_id": "w_60ce", "status": "active"})
        out = check_watches_answers.pop(0) if len(check_watches_answers) > 1 else check_watches_answers[0]
        if out is None:
            return 200, _tool({"results": [{"watch_id": state["watch_id"]}]})
        return (out, "") if isinstance(out, int) else (200, out)

    return post, state


@pytest.fixture()
def quiet(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(mcp, "wait_ready", lambda base, timeout_s=240.0: None)
    monkeypatch.setattr("time.sleep", waits.append)

    def no_counts(*a, **k):
        raise OSError("not in this test")

    monkeypatch.setattr(mcp.urllib.request, "urlopen", no_counts)
    return waits


def test_a_clean_round_trip_has_nothing_to_report(monkeypatch):
    post, state = _server([None])
    monkeypatch.setattr(mcp, "_post", post)
    assert mcp.check("https://example.test", "9.9.9") == []
    assert state["calls"] == ["initialize", "tools/list", "watch_intent", "check_watches"]


def test_a_call_the_server_did_not_finish_says_so_with_the_raw_answer(monkeypatch):
    post, _ = _server([""])
    monkeypatch.setattr(mcp, "_post", post)
    problems = mcp.check("https://example.test")
    assert len(problems) == 1
    assert problems[0].startswith("check_watches: " + mcp.NO_RESULT) and "body ''" in problems[0]
    assert "'None'" not in problems[0]


def test_a_cut_stream_is_not_a_crash_of_the_check(monkeypatch):
    post, _ = _server(['event: message\ndata: {"jsonrpc":"2.0","id":4,"resu'])
    monkeypatch.setattr(mcp, "_post", post)
    problems = mcp.check("https://example.test")
    assert len(problems) == 1 and mcp.NO_RESULT in problems[0] and '"resu' in problems[0]


def test_an_unfinished_call_is_asked_once_more(monkeypatch, quiet, capsys):
    post, state = _server(["", None])
    monkeypatch.setattr(mcp, "_post", post)
    assert mcp.main(["x", "https://example.test"]) == 0
    assert state["calls"].count("check_watches") == 2 and quiet == [30]
    assert "round trip ok" in capsys.readouterr().out


def test_a_server_that_stops_every_time_still_fails(monkeypatch, quiet, capsys):
    post, state = _server([""])
    monkeypatch.setattr(mcp, "_post", post)
    assert mcp.main(["x", "https://example.test"]) == 1
    assert state["calls"].count("check_watches") == 2 and quiet == [30]
    assert mcp.NO_RESULT in capsys.readouterr().out


def test_a_wrong_answer_is_not_asked_again(monkeypatch, quiet):
    post, state = _server([_tool({"results": [{"watch_id": "w_other"}]})])
    monkeypatch.setattr(mcp, "_post", post)
    assert mcp.main(["x", "https://example.test"]) == 1
    assert state["calls"].count("check_watches") == 1 and quiet == []
