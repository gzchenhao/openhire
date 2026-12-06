"""Ask a hosted OpenHire endpoint for its public pages: /check-company (a third-party site
links to it), /checklist, /check-company.json and /connect.

Usage: python3 scripts/hosted_pages_check.py <base-url>

Exit 0 when all four answer 200 with their own content; 1 otherwise. deploy-hosted.yml runs
it after each deploy and in the daily check.

A 5xx or a refused connection is asked again a few times before it counts, because a free
host refuses for a moment when it has just switched to a new version, is waking, or is
swapping its snapshot: run 47622918175 (0.9.0, 2026-12-06) went red on a single 503 from
/check-company in the same second /mcp had answered on the new version. A page that answers
with the wrong content, or with a 4xx, fails at once: waiting does not fix those. Standard
library only, so it runs on a bare runner.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

TRIES = 6
PAUSE_S = 20.0


def _is_feed(body: str) -> bool:
    try:
        d = json.loads(body)
    except ValueError:
        return False
    return isinstance(d, dict) and d.get("schema") == 1 and d.get("title") == "查公司"


# (path, what the body must be, how to say it when it is not)
PAGES = [
    ("/check-company?from=earlytip", lambda b: "<title>查公司</title>" in b, "the title 查公司"),
    ("/checklist", lambda b: "求职清单" in b, "求职清单"),
    ("/check-company.json", _is_feed, "schema 1 with the title 查公司"),
    ("/connect", lambda b: "连接向导" in b, "连接向导"),
]


def fetch(url: str, tries: int = TRIES, pause_s: float = PAUSE_S, opener=None, sleep=time.sleep) -> tuple[int, str]:
    """(status, body). Status 0 means no HTTP answer at all. Only a 5xx or no answer is retried."""
    opener = opener or urllib.request.urlopen
    last: tuple[int, str] = (0, "")
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "openhire-deploy-check"})
            with opener(req, timeout=60) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:      # before URLError: it is a subclass
            if e.code < 500:
                return e.code, ""
            last = (e.code, "")
        except (urllib.error.URLError, OSError) as e:
            last = (0, str(e))
        if attempt < tries:
            print(f"{url}: attempt {attempt} got {last[0] or last[1]}; asking again in {pause_s:.0f}s")
            sleep(pause_s)
    return last


def check(base: str, **fetch_kwargs) -> list[str]:
    """Problems found; empty when every page answers with its own content."""
    problems = []
    for path, ok, expected in PAGES:
        url = base.rstrip("/") + path
        status, body = fetch(url, **fetch_kwargs)
        if status != 200:
            problems.append(f"{url}: {'no answer (' + body[:120] + ')' if status == 0 else 'HTTP ' + str(status)}")
        elif not ok(body):
            problems.append(f"{url}: answered 200 without {expected}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__.strip().splitlines()[3])
        return 2
    problems = check(argv[1])
    for p in problems:
        print(p)
    if not problems:
        print("pages ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
