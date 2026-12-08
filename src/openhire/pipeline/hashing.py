"""Content hashing + text normalization for change/relist detection."""

from __future__ import annotations

import hashlib
import re

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s]")

# What a row's content_hash says when the public snapshot left its text out: a posting taken
# down more than `snapshot.TEXT_KEPT_DAYS` days before the snapshot was built (0.9.10). It is
# not a digest, so it equals no hash a reader computes: if the employer's system returns the
# same id again, ingest sees "changed" and stores the text it was just given. Written only
# by `snapshot.build_snapshot`, and only into the public snapshot, never into the archive.
TEXT_NOT_KEPT = "text-not-kept"


def normalize_text(s: str | None) -> str:
    """Lowercase, collapse whitespace — the canonical form used for hashing."""
    if not s:
        return ""
    return _WS.sub(" ", s.strip().lower())


def content_hash(title: str, description: str) -> str:
    """sha256 over normalized title + description (README §变更检测)."""
    basis = normalize_text(title) + "\n" + normalize_text(description)
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def normalize_title(title: str | None) -> str:
    """Aggressive title normalization for relist detection: drop punctuation too,
    so 'Sr. LLM Engineer' and 'Sr LLM Engineer' collapse together."""
    return _WS.sub(" ", _PUNCT.sub(" ", normalize_text(title))).strip()
