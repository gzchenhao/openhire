"""Runtime configuration for OpenHire.

Everything is environment-driven so the same code runs on a laptop (SQLite) and in
production (Postgres). No secrets are ever committed; the Anthropic key is injected
via OPENHIRE_ANTHROPIC_API_KEY / ANTHROPIC_API_KEY only when LLM extraction runs.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

from dotenv import load_dotenv

load_dotenv()

# --- Storage -----------------------------------------------------------------
# Client-side state lives under ~/.openhire (fingerprint, config, receipts).
CLIENT_HOME = Path(os.environ.get("OPENHIRE_HOME", Path.home() / ".openhire"))

# Default local dev database is a SQLite file next to the client state. Point
# OPENHIRE_DATABASE_URL at a Postgres DSN for production
# (e.g. postgresql+psycopg://user:pass@host/openhire).
_DEFAULT_SQLITE = CLIENT_HOME / "openhire.db"
DATABASE_URL = os.environ.get(
    "OPENHIRE_DATABASE_URL",
    f"sqlite+pysqlite:///{_DEFAULT_SQLITE.as_posix()}",
)

# --- Crawl politeness ---------------------------------------------------------
# Never hit the same tenant more than once per this window.
MIN_TENANT_INTERVAL_MINUTES = int(os.environ.get("OPENHIRE_MIN_TENANT_INTERVAL_MIN", "30"))
# Global cap on concurrent outbound ATS requests.
MAX_GLOBAL_CONCURRENCY = int(os.environ.get("OPENHIRE_MAX_CONCURRENCY", "5"))
HTTP_TIMEOUT_SECONDS = float(os.environ.get("OPENHIRE_HTTP_TIMEOUT", "30"))
USER_AGENT = os.environ.get(
    "OPENHIRE_USER_AGENT",
    "openhire/0.1 (+https://openhire.dev; public-ATS-reader; contact via github)",
)

# Bootstrap snapshot (public jobs/companies only) — a GitHub Release asset, NOT in the
# wheel. `ohp bootstrap` and the server's first start download this. Override for testing.
DEFAULT_SNAPSHOT_URL = "https://github.com/gzchenhao/openhire/releases/download/v0.1.0/openhire-index.db.gz"
SNAPSHOT_URL = os.environ.get("OPENHIRE_SNAPSHOT_URL", DEFAULT_SNAPSHOT_URL)
# The full history beside it (0.9.10): the same rows, and the text of every posting however
# long ago it closed. The snapshot above keeps a closed posting's text for 30 days. Nothing
# downloads this on its own; it is where the weekly refresh starts, and what a reader is
# pointed to when they ask for a text the snapshot no longer carries.
ARCHIVE_URL = "https://github.com/gzchenhao/openhire/releases/download/v0.1.0/openhire-archive.db.gz"
# The same file on CNB (Tencent's code hosting, reachable from mainland China where GitHub
# often is not), copied from GitHub every 6 hours by the repository's .cnb.yml. Tried only
# when the default GitHub source fails, and held to the same checks; a URL the user set in
# OPENHIRE_SNAPSHOT_URL is used alone. Comma-separated to override; empty to turn it off.
SNAPSHOT_MIRRORS = tuple(
    u.strip() for u in os.environ.get(
        "OPENHIRE_SNAPSHOT_MIRRORS",
        "https://cnb.cool/gzchenhao/openhire/-/releases/download/snapshot/openhire-index.db.gz",
    ).split(",") if u.strip()
)

# --- Freshness tiers ----------------------------------------------------------
# Companies with a change in the last N days are polled on the hot cadence.
FRESHNESS_HOT_WINDOW_DAYS = int(os.environ.get("OPENHIRE_HOT_WINDOW_DAYS", "7"))
FRESHNESS_HOT_INTERVAL_HOURS = int(os.environ.get("OPENHIRE_HOT_INTERVAL_HOURS", "6"))
FRESHNESS_COLD_INTERVAL_HOURS = int(os.environ.get("OPENHIRE_COLD_INTERVAL_HOURS", "24"))

# --- LLM extraction -----------------------------------------------------------
ANTHROPIC_API_KEY = os.environ.get("OPENHIRE_ANTHROPIC_API_KEY") or os.environ.get(
    "ANTHROPIC_API_KEY"
)
# Which extractor to use: "auto" | "anthropic" | "deepseek" | "heuristic".
EXTRACTOR = os.environ.get("OPENHIRE_EXTRACTOR", "auto")
EXTRACTION_MODEL = os.environ.get("OPENHIRE_EXTRACTION_MODEL", "claude-haiku-4-5-20251001")

# DeepSeek (OpenAI-compatible) — cheap backend for the simple skills/remote/salary task.
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = os.environ.get("OPENHIRE_DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.environ.get("OPENHIRE_DEEPSEEK_MODEL", "deepseek-chat")

# Zhipu GLM (OpenAI-compatible) — a coding-plan backend, so extraction costs no cash.
# NOTE the base URL: the *coding* path. The standard /api/paas/v4 rejects plan keys with
# error 1113 ("no resource package"). Key comes from .env only; never committed.
ZHIPU_API_KEY = os.environ.get("ZHIPU_API_KEY")
GLM_BASE_URL = os.environ.get(
    "OPENHIRE_GLM_BASE_URL", "https://open.bigmodel.cn/api/coding/paas/v4"
)
GLM_MODEL = os.environ.get("OPENHIRE_GLM_MODEL", "glm-5.3-flash")


class ZhipuKey(NamedTuple):
    key: str
    base_url: str
    model: str


def zhipu_api_keys() -> list[ZhipuKey]:
    """Every configured Zhipu key with ITS OWN endpoint + model, in try-order.

    ZHIPU_API_KEY stays the on/off switch (no primary, no GLM — `make_glm_extractor`
    enforces that); ZHIPU_API_KEY_2 … ZHIPU_API_KEY_9 are backups the extractor
    hot-swaps to when the active key's quota runs out (HTTP 429 / code 1310) or the
    key is invalid (HTTP 401). DeepSeek is only reached when every key here is spent.

    Keys are not interchangeable: a coding-plan key only works on the coding endpoint
    with the 5.3 family, while a token-billed resource-pack key lives on the standard
    /api/paas/v4 endpoint with whatever model the pack covers (glm-4.7, glm-4.5-air…).
    So each numbered slot takes optional companions:
        ZHIPU_API_KEY_2_MODEL=glm-4.7
        ZHIPU_API_KEY_2_BASE_URL=https://open.bigmodel.cn/api/paas/v4
    missing companions fall back to the global GLM_MODEL / GLM_BASE_URL. Read lazily
    so tests can monkeypatch; blank/whitespace slots are skipped — an unfilled
    `ZHIPU_API_KEY_3=` line in .env is not an error.
    """
    out: list[ZhipuKey] = []
    if ZHIPU_API_KEY and ZHIPU_API_KEY.strip():
        out.append(ZhipuKey(ZHIPU_API_KEY.strip(), GLM_BASE_URL, GLM_MODEL))
    for i in range(2, 10):
        k = os.environ.get(f"ZHIPU_API_KEY_{i}")
        if not k or not k.strip():
            continue
        out.append(
            ZhipuKey(
                k.strip(),
                (os.environ.get(f"ZHIPU_API_KEY_{i}_BASE_URL") or GLM_BASE_URL).strip(),
                (os.environ.get(f"ZHIPU_API_KEY_{i}_MODEL") or GLM_MODEL).strip(),
            )
        )
    return out

# JD text is capped before extraction to bound token cost (skills/remote sit early in a JD).
EXTRACTION_JD_CHAR_CAP = int(os.environ.get("OPENHIRE_JD_CHAR_CAP", "4000"))

# DeepSeek deepseek-chat list price in CNY per 1M tokens (cache-miss input / output).
# Used only for budget reporting + the hard cost ceiling; override if pricing changes.
DEEPSEEK_PRICE_INPUT_CNY = float(os.environ.get("OPENHIRE_DEEPSEEK_PRICE_IN", "2.0"))
DEEPSEEK_PRICE_OUTPUT_CNY = float(os.environ.get("OPENHIRE_DEEPSEEK_PRICE_OUT", "8.0"))
# Hard stop: the rebuild halts and asks before spending beyond this (CNY).
EXTRACTION_COST_CEILING_CNY = float(os.environ.get("OPENHIRE_COST_CEILING_CNY", "50.0"))

# GLM runs inside a prepaid coding plan: tokens are metered by the plan, not billed per
# call, so the marginal CASH cost is zero. Tokens are still counted and reported.
GLM_PRICE_INPUT_CNY = float(os.environ.get("OPENHIRE_GLM_PRICE_IN", "0.0"))
GLM_PRICE_OUTPUT_CNY = float(os.environ.get("OPENHIRE_GLM_PRICE_OUT", "0.0"))


def ensure_client_home() -> Path:
    CLIENT_HOME.mkdir(parents=True, exist_ok=True)
    return CLIENT_HOME
