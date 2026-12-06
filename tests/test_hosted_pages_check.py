"""scripts/hosted_pages_check.py: the page check the deploy and the daily job run against the
hosted endpoint. The 0.9.0 deploy (run 47622918175) went red on one 503 from /check-company
seconds after /mcp had answered on the new version; a 5xx is now asked again, and anything
waiting cannot fix still fails at once."""
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hosted_pages_check", ROOT / "scripts" / "hosted_pages_check.py")
pages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pages)

GOOD = {
    "/check-company?from=earlytip": "<html><title>查公司</title></html>",
    "/checklist": "<h1>求职清单</h1>",
    "/check-company.json": json.dumps({"schema": 1, "title": "查公司", "html": "<h2>x</h2>"}),
    "/connect": "<h1>连接向导</h1>",
}


class _Resp:
    def __init__(self, body: str):
        self.status, self._b = 200, body.encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _opener(script: dict):
    """script: path -> list of outcomes consumed one per call (an int is an HTTP error, a str
    a 200 body, an Exception is raised); the last outcome repeats."""
    calls: list[str] = []

    def opener(req, timeout=None):
        path = req.full_url.split("example.test", 1)[1]
        calls.append(path)
        outcomes = script[path]
        out = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        if isinstance(out, int):
            raise urllib.error.HTTPError(req.full_url, out, "x", {}, io.BytesIO(b""))
        if isinstance(out, Exception):
            raise out
        return _Resp(out)

    return opener, calls


def _run(script):
    opener, calls = _opener(script)
    waits: list[float] = []
    problems = pages.check("https://example.test/", opener=opener, sleep=waits.append)
    return problems, calls, waits


def test_all_four_pages_answer():
    problems, calls, waits = _run({k: [v] for k, v in GOOD.items()})
    assert problems == [] and waits == [] and calls == list(GOOD)


def test_a_503_right_after_a_version_switch_is_asked_again():
    script = {k: [v] for k, v in GOOD.items()}
    script["/check-company?from=earlytip"] = [503, 503, GOOD["/check-company?from=earlytip"]]
    problems, calls, waits = _run(script)
    assert problems == []
    assert calls.count("/check-company?from=earlytip") == 3 and waits == [pages.PAUSE_S, pages.PAUSE_S]


def test_a_refused_connection_is_asked_again():
    script = {k: [v] for k, v in GOOD.items()}
    script["/connect"] = [urllib.error.URLError("connection refused"), GOOD["/connect"]]
    problems, _, waits = _run(script)
    assert problems == [] and len(waits) == 1


def test_a_host_that_stays_down_still_fails():
    script = {k: [v] for k, v in GOOD.items()}
    script["/checklist"] = [503]
    problems, calls, waits = _run(script)
    assert len(problems) == 1 and "/checklist: HTTP 503" in problems[0]
    assert calls.count("/checklist") == pages.TRIES and len(waits) == pages.TRIES - 1


@pytest.mark.parametrize("code", [404, 421, 429])
def test_a_4xx_fails_at_once(code):
    script = {k: [v] for k, v in GOOD.items()}
    script["/connect"] = [code]
    problems, calls, waits = _run(script)
    assert problems == [f"https://example.test/connect: HTTP {code}"]
    assert calls.count("/connect") == 1 and waits == []


def test_wrong_content_fails_at_once():
    script = {k: [v] for k, v in GOOD.items()}
    script["/check-company?from=earlytip"] = ["<title>OpenHire</title>"]
    script["/check-company.json"] = [json.dumps({"schema": 2, "title": "查公司"})]
    problems, calls, waits = _run(script)
    assert len(problems) == 2 and waits == []
    assert "without the title 查公司" in problems[0] and "without schema 1" in problems[1]


def test_the_pages_checked_are_the_routes_the_host_serves():
    from starlette.testclient import TestClient

    from openhire import hosted
    from openhire.mcp_server import mcp

    client = TestClient(hosted.build_app(mcp))
    for path, ok, expected in pages.PAGES:
        r = client.get(path)
        assert r.status_code == 200 and ok(r.text), (path, expected)


def test_both_jobs_run_the_script_and_no_bare_curl_checks_a_page():
    wf = (ROOT / ".github" / "workflows" / "deploy-hosted.yml").read_text(encoding="utf-8")
    assert wf.count('python3 scripts/hosted_pages_check.py "$HOSTED_URL"') == 2
    for line in wf.splitlines():
        if "curl" in line and "-f" in line.split("curl", 1)[1].split('"')[0]:
            assert "/check-company" not in line and "/checklist" not in line and "/connect" not in line, line
    assert "check_only" in wf and "!inputs.check_only" in wf, "a manual run can check without deploying"
