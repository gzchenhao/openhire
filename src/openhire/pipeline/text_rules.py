"""What a scan needs from a posting's text, read once and kept beside the row (0.9.4).

The level, the years asked for, the hiring track and whether a new graduate is in scope are
read from the posting's own words (pipeline.extract). Until 0.9.4 a search that filters on
them ran those rules over every live description at query time: about 3.5 ms a row, so a
search for entry-level roles on the 2026-11-30 index (25,706 live rows) took about two
minutes (reports/163). The rules have not changed; their answers are now stored on the row
(`jobs.text_rules`, with `jobs.text_rules_v`) and a scan reads the stored answer.

A stored answer is used only while it is the answer today's code would give:

- `text_rules_v` is RULES_VERSION, a digest of the rule module's source. Any edit to the
  rules makes every stored answer stale at once; a stale row is read the old way (its text,
  the rules, at query time), so the result never depends on the cache, only the speed does.
- writing a row's title or description through the ORM clears its version (db.models).
- `stamp_stale` (the weekly snapshot runs it as `ohp text-rules`) also compares a digest of
  the text each answer was read from, so a change made in plain SQL is caught there.

Nothing here is a ranking input: these are the same hard filters as before.
"""

from __future__ import annotations

import functools
import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping

from . import extract

# Bump when the SHAPE of the stored answer changes (a field added or renamed).
_SHAPE = "1"

FIELDS = ("level", "min_years", "hire_track", "entry")


def version_of(source: bytes) -> str:
    """The version a given rule-module source stands for. Line endings do not count: the same
    code checked out on Windows must not look like different rules."""
    normalised = source.replace(b"\r\n", b"\n")
    return hashlib.sha1(_SHAPE.encode() + b"\n" + normalised).hexdigest()[:12]


# What RULES_VERSION is when the rule module's source cannot be read (a frozen build). Never
# written to a row and never equal to one, so nothing stored is trusted and every row is
# read from its text.
UNREADABLE = "unreadable"


def _current_version() -> str:
    try:
        return version_of(Path(extract.__file__).read_bytes())
    except (OSError, TypeError):
        return UNREADABLE


RULES_VERSION = _current_version()


def text_digest(title: str | None, description: str | None) -> str:
    """A short digest of exactly what the rules read."""
    return hashlib.sha1(f"{title or ''}\x00{description or ''}".encode("utf-8", "surrogatepass")).hexdigest()[:12]


def compute(title: str | None, description: str | None) -> dict[str, Any]:
    """The answers a scan filters on, from the posting's own words.

    level: pipeline.extract.seniority_for. min_years, hire_track, entry: the same-named
    answers of requirements_from_text (entry is its entry_level: True, False or None)."""
    req = extract.requirements_from_text(title, description)
    return {
        "level": extract.seniority_for(title, description),
        "min_years": req["min_years"],
        "hire_track": req["hire_track"],
        "entry": req["entry_level"],
    }


class FromText:
    """The same answers for one posting, each read from the text only when asked for.

    A row without a stored answer is read at query time, and a search that filters on the
    level alone must not pay for the years as well: reading the level takes about a tenth of
    reading the requirements. Indexing is all a scan does with the result (`rules["level"]`)."""

    __slots__ = ("_title", "_description", "_level", "_req")

    def __init__(self, title: str | None, description: str | None):
        self._title, self._description = title, description
        self._level: str | None = None
        self._req: dict | None = None

    def __getitem__(self, key: str):
        if key == "level":
            if self._level is None:
                self._level = extract.seniority_for(self._title, self._description)
            return self._level
        if self._req is None:
            self._req = extract.requirements_from_text(self._title, self._description)
        return self._req[{"min_years": "min_years", "hire_track": "hire_track", "entry": "entry_level"}[key]]


def encode(rules: dict[str, Any], title: str | None, description: str | None) -> str:
    return json.dumps({"h": text_digest(title, description), **{k: rules[k] for k in FIELDS}},
                      ensure_ascii=False, separators=(",", ":"))


def decode(stored: str | None) -> dict[str, Any] | None:
    """The stored answer, or None when it is missing or not one of ours."""
    if not stored:
        return None
    try:
        d = json.loads(stored)
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict) or any(k not in d for k in FIELDS):
        return None
    return d


def stamp(job) -> dict[str, Any]:
    """Read the rules for this row now and keep the answer on it. Call AFTER the row's title
    and description are set: writing either clears the version."""
    rules = compute(job.title, job.description_raw)
    job.text_rules = encode(rules, job.title, job.description_raw)
    job.text_rules_v = None if RULES_VERSION == UNREADABLE else RULES_VERSION
    return rules


def cached(version: str | None, stored: str | None) -> dict[str, Any] | None:
    """The stored answer when today's rules wrote it, else None."""
    if version != RULES_VERSION or RULES_VERSION == UNREADABLE:
        return None
    return decode(stored)


# `encode` writes the digest first: {"h":"<12 hex>",<the four answers>}. The digest is a
# row's own; what follows it is one of a few hundred different answers on 28,000 rows.
_DIGEST_FIRST = '{"h":"'


@functools.lru_cache(maxsize=8192)
def _answers_after_digest(rest: str) -> Mapping[str, Any] | None:
    d = decode("{" + rest)
    return None if d is None else MappingProxyType({k: d[k] for k in FIELDS})


def answers(version: str | None, stored: str | None) -> Mapping[str, Any] | None:
    """The four answers `cached` gives (FIELDS, without the digest), for a scan that asks
    this of every live row: the same answer is decoded once, not once a row. Read-only, and
    shared between the rows that carry it. None wherever `cached` is None."""
    if version != RULES_VERSION or RULES_VERSION == UNREADABLE or not stored:
        return None
    if stored.startswith(_DIGEST_FIRST):
        end = stored.find('",', len(_DIGEST_FIRST))
        if end > 0 and stored[len(_DIGEST_FIRST):end].isalnum():
            got = _answers_after_digest(stored[end + 2:])
            if got is not None:
                return got
    d = decode(stored)
    return None if d is None else {k: d[k] for k in FIELDS}


def stamp_stale(session, *, every_row: bool = False, verify_text: bool = True, batch: int = 400,
                pause: float = 0.0, on_batch: Callable[[int, int], None] | None = None) -> dict[str, int]:
    """Bring the stored answers up to date. Idempotent.

    A row is stamped when it has no answer, when another version of the rules wrote its
    answer, or (`verify_text`, the default) when its text is not the text the answer was read
    from. With `verify_text` off only rows whose version is missing or not today's are read
    at all: that is the cheap pass a running server makes on its own index. By default only
    rows that are not delisted (the rows a scan can reach); `every_row` takes the delisted
    too. Commits per batch, sleeping `pause` seconds after each. Returns
    {"checked", "stamped", "fresh"}."""
    import time

    from sqlalchemy import or_, select

    from ..db.models import Job

    if RULES_VERSION == UNREADABLE:
        # No version to write, so nothing stored could ever be used: do not read the index
        # for it (a server would otherwise redo the whole pass at every start).
        return {"checked": 0, "stamped": 0, "fresh": 0}
    stmt = select(Job.id)
    if not every_row:
        stmt = stmt.where(Job.delisted_at.is_(None))
    if not verify_text:
        stmt = stmt.where(or_(Job.text_rules_v.is_(None), Job.text_rules_v != RULES_VERSION))
    ids = [row[0] for row in session.execute(stmt)]
    checked = stamped = 0
    for start in range(0, len(ids), batch):
        chunk = ids[start:start + batch]
        for job in session.execute(select(Job).where(Job.id.in_(chunk))).scalars():
            checked += 1
            have = cached(job.text_rules_v, job.text_rules)
            if have is not None and (not verify_text or have.get("h") == text_digest(job.title, job.description_raw)):
                continue
            stamp(job)
            stamped += 1
        session.commit()
        session.expunge_all()
        if on_batch is not None:
            on_batch(checked, stamped)
        if pause:
            time.sleep(pause)
    return {"checked": checked, "stamped": stamped, "fresh": checked - stamped}
