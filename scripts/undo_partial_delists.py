"""One-off data repair for postings marked closed on the strength of a partial list (reports/166).

Until 0.9.6 a paginated reader that was refused part-way through a board's list returned the
pages it had as if they were the whole board, and ingest marked every posting it had not
reached as closed. Two employers in the public index carry such marks:

* NVIDIA (`nvidia`, Workday). The board holds more postings than Workday's list will serve
  (it stops at 2,000), and the weekly reads of 2026-11-17, 11-30 and 12-07 were refused after
  far fewer (the snapshot shows 1,919, 220 and 20 postings marked closed on those days, and a
  20-posting read on 12-07). No "closed" mark on an NVIDIA row to date rests on a whole list,
  so every one of them is withdrawn, and so is every relist count: a "relisted" posting is a
  new id whose title matched a closed sibling, and those siblings were never known closed.
* State Street (`state-street-hk`, Workday, Hong Kong postings only). Three postings were
  marked closed on 2026-12-07 by a read that returned no Hong Kong posting from a worldwide
  board the same runner was being rate-limited on that day. Whether that list was whole
  cannot be told from what was stored, so the marks are withdrawn: not known closed.

Withdrawing a mark does not call a posting live. Each row keeps its `verified_at`, the last
day the employer's system returned it, and search counts a posting as live only when that is
within 30 days (service.live_clause): a row last returned in early November reads as "not
verified recently", which is what we actually know.

Each rule is bounded by the day this repair was written, so a later, well-founded mark is
never touched and the script is safe to run every week.

A second repair, for four employers that moved from Greenhouse to Ashby on 2026-10-29
(ClickHouse, Wayve, Amplitude, Carbon Robotics). Until 0.9.6 the first read of the new board
matched its ids against the old board's closed postings by title and counted a relist: 45 rows
in the 2026-12-07 snapshot, each with a count of exactly 1 and a first-seen date inherited
from an old-board row, 32 of them live. A posting carried over to a new system was not closed
and put up again. Those counts are set back to 0, and `companies.board_since` is set to the
day of the move, which is what ingest now reads to keep the two boards apart. The repair runs
once per employer: it is skipped as soon as `board_since` is set, so a real re-post on the
new board is never reset later. `first_seen_at` is left as it is: the day the id first
appeared on the new board was not recorded, and the employer's own posted date is what the
tools show for these rows.

Usage:  python scripts/undo_partial_delists.py <sqlite file> [--apply]
Without --apply it only reports.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
import sys

from openhire.pipeline.ghost_score import compute_ghost_score

# company id -> (marks made before this day are withdrawn, also reset relist counts)
_BEFORE = "2026-12-09"
RULES: dict[str, bool] = {
    "nvidia": True,
    "state-street-hk": False,
}


# Employers `ohp seed` pointed at a new board before 0.9.6, when nothing recorded the day.
# In the 2026-12-07 snapshot the old boards' rows were last returned on or before 2026-10-13
# and the new boards' rows first on 2026-11-02, so the day the seed list changed separates
# them. Stored the way SQLAlchemy stores a UTC timestamp in SQLite.
BOARD_MOVES: dict[str, str] = {
    "clickhouse": "2026-10-29 00:00:00.000000",
    "wayve": "2026-10-29 00:00:00.000000",
    "amplitude": "2026-10-29 00:00:00.000000",
    "carbonrobotics": "2026-10-29 00:00:00.000000",
}


def _dt(value) -> dt.datetime | None:
    if not value:
        return None
    try:
        d = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def repair(conn: sqlite3.Connection, apply: bool, now: dt.datetime | None = None) -> dict[str, dict[str, int]]:
    """Withdraw the marks; returns {company_id: {"reopened": n, "relist_reset": n}}."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out: dict[str, dict[str, int]] = {}
    for company_id, reset_relists in RULES.items():
        reopened = conn.execute(
            "SELECT count(*) FROM jobs WHERE company_id = ? AND delisted_at IS NOT NULL AND delisted_at < ?",
            (company_id, _BEFORE),
        ).fetchone()[0]
        relists = 0
        if reset_relists:
            relists = conn.execute(
                "SELECT count(*) FROM jobs WHERE company_id = ? AND relist_count > 0 AND first_seen_at < ?",
                (company_id, _BEFORE),
            ).fetchone()[0]
        out[company_id] = {"reopened": reopened, "relist_reset": relists}
        if not apply or not (reopened or relists):
            continue
        conn.execute(
            "UPDATE jobs SET delisted_at = NULL WHERE company_id = ? AND delisted_at IS NOT NULL AND delisted_at < ?",
            (company_id, _BEFORE),
        )
        if reset_relists:
            rows = conn.execute(
                "SELECT id, posted_at, first_seen_at FROM jobs WHERE company_id = ? AND relist_count > 0 "
                "AND first_seen_at < ?",
                (company_id, _BEFORE),
            ).fetchall()
            for job_id, posted_at, first_seen_at in rows:
                anchor = _dt(posted_at) or _dt(first_seen_at) or now
                conn.execute(
                    "UPDATE jobs SET relist_count = 0, ghost_score = ? WHERE id = ?",
                    (compute_ghost_score(0, anchor, now), job_id),
                )
    if apply:
        conn.commit()
    return out


def repair_moves(conn: sqlite3.Connection, apply: bool, now: dt.datetime | None = None) -> dict[str, dict[str, int]]:
    """Reset relist counts that rest on the old board's postings, and record the day of the
    move; returns {company_id: {"relist_reset": n, "board_since_set": 0 or 1}}. Once per
    employer: nothing is touched where `board_since` is already set, or the column is absent."""
    now = now or dt.datetime.now(dt.timezone.utc)
    has_column = any(r[1] == "board_since" for r in conn.execute("PRAGMA table_info(companies)"))
    out: dict[str, dict[str, int]] = {}
    for company_id, since in BOARD_MOVES.items():
        pending = 0
        if has_column:
            pending = conn.execute(
                "SELECT count(*) FROM companies WHERE id = ? AND board_since IS NULL", (company_id,)
            ).fetchone()[0]
        rows = []
        if pending:
            # A row the new board returned, whose first-seen date is older than the new board.
            rows = conn.execute(
                "SELECT id, posted_at, first_seen_at FROM jobs WHERE company_id = ? AND relist_count > 0 "
                "AND verified_at >= ? AND first_seen_at < ?",
                (company_id, since, since),
            ).fetchall()
        out[company_id] = {"relist_reset": len(rows), "board_since_set": pending}
        if not apply or not pending:
            continue
        for job_id, posted_at, first_seen_at in rows:
            anchor = _dt(posted_at) or _dt(first_seen_at) or now
            conn.execute(
                "UPDATE jobs SET relist_count = 0, ghost_score = ? WHERE id = ?",
                (compute_ghost_score(0, anchor, now), job_id),
            )
        conn.execute("UPDATE companies SET board_since = ? WHERE id = ? AND board_since IS NULL", (since, company_id))
    if apply:
        conn.commit()
    return out


def main(path: str, apply: bool) -> None:
    conn = sqlite3.connect(path)
    try:
        result = repair(conn, apply)
        moves = repair_moves(conn, apply)
    finally:
        conn.close()
    note = "" if apply else "  (report only; pass --apply)"
    for company_id, n in result.items():
        print(f"{company_id}: closed marks withdrawn {n['reopened']}, relist counts reset {n['relist_reset']}" + note)
    for company_id, n in moves.items():
        print(f"{company_id}: relist counts from the old board reset {n['relist_reset']}, "
              f"day of the move recorded {'yes' if n['board_since_set'] else 'already'}" + note)


if __name__ == "__main__":
    main(sys.argv[1], "--apply" in sys.argv)
