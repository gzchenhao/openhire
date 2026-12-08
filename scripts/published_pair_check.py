"""Are the two published index files the pair they claim to be?

    python scripts/published_pair_check.py <snapshot> <archive>

Each argument is a URL or a local path, of a .db.gz or of the SQLite file itself. The weekly
workflow runs it against the two Release assets right after uploading them, fetched over the
public URLs the way a stranger gets them.

The archive (openhire-archive.db.gz) is the whole public index: every row with everything
read about it. The snapshot (openhire-index.db.gz) is what clients download. It must be the
archive with one thing taken out, the description of a posting the employer took down more
than `TEXT_KEPT_DAYS` days before the newest verification in the file, and nothing else may
differ: not a row, not their order, not another column, not the text of any live posting or
of one closed more recently. A row whose text was left out says so in `content_hash`.

Exit code 0 when all of that holds, 1 with the list of what does not. Reads only; nothing
about any user is in either file (the build refuses to make one that has).
"""

from __future__ import annotations

import gzip
import shutil
import sqlite3
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openhire.pipeline.hashing import TEXT_NOT_KEPT  # noqa: E402
from openhire.pipeline.snapshot import TEXT_KEPT_DAYS  # noqa: E402

_GZIP_MAGIC = b"\x1f\x8b"


def _as_db(source: str, workdir: Path, name: str) -> Path:
    """The SQLite file behind a URL or path, gunzipped when it is gzipped."""
    raw = workdir / f"{name}.raw"
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source) as r, open(raw, "wb") as out:
            shutil.copyfileobj(r, out)
    else:
        shutil.copyfile(source, raw)
    with open(raw, "rb") as f:
        gzipped = f.read(2) == _GZIP_MAGIC
    db = workdir / f"{name}.db"
    if gzipped:
        with gzip.open(raw, "rb") as f_in, open(db, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        raw.unlink()
    else:
        raw.replace(db)
    return db


def check_pair(snapshot_db: Path, archive_db: Path, kept_days: int = TEXT_KEPT_DAYS) -> tuple[dict, list[str]]:
    """(what was counted, what is wrong). An empty second list is a pass."""
    con = sqlite3.connect("file::memory:", uri=True)
    try:
        for name, path in (("snap", snapshot_db), ("arch", archive_db)):
            con.execute(f"ATTACH DATABASE ? AS {name}", (f"file:{path}?mode=ro",))
        one = lambda q, *a: con.execute(q, a).fetchone()[0]  # noqa: E731
        problems: list[str] = []

        def must_be_zero(n: int, what: str) -> None:
            if n:
                problems.append(f"{n} {what}")

        facts = {
            "rows": one("SELECT count(*) FROM snap.jobs"),
            "archive_rows": one("SELECT count(*) FROM arch.jobs"),
            "companies": one("SELECT count(*) FROM snap.companies"),
            "text_left_out": one("SELECT count(*) FROM snap.jobs WHERE content_hash = ?", TEXT_NOT_KEPT),
            "newest_verification": one("SELECT max(verified_at) FROM arch.jobs"),
            "kept_days": kept_days,
        }
        if facts["rows"] != facts["archive_rows"]:
            problems.append(f"the snapshot has {facts['rows']} postings, the archive {facts['archive_rows']}")
        order = lambda db: [r[0] for r in con.execute(f"SELECT id FROM {db}.jobs ORDER BY rowid")]  # noqa: E731
        if order("snap") != order("arch"):
            problems.append("the two files do not hold the same postings in the same order")

        for table in ("companies", "jobs"):
            cols = [r[1] for r in con.execute(f"PRAGMA arch.table_info({table})")]
            if cols != [r[1] for r in con.execute(f"PRAGMA snap.table_info({table})")]:
                problems.append(f"the two files do not have the same {table} columns")
                continue
            same = ", ".join(c for c in cols if table != "jobs" or c not in ("description_raw", "content_hash"))
            for a, b in (("arch", "snap"), ("snap", "arch")):
                must_be_zero(
                    one(f"SELECT count(*) FROM (SELECT {same} FROM {a}.{table} EXCEPT SELECT {same} FROM {b}.{table})"),
                    f"{table} rows of the {'archive' if a == 'arch' else 'snapshot'} differ from the other file "
                    "outside the description")

        must_be_zero(one("SELECT count(*) FROM arch.jobs WHERE content_hash = ?", TEXT_NOT_KEPT),
                     "postings in the archive are held without their text: it is not the full history")
        newest = facts["newest_verification"]
        old_closed = ("a.delisted_at IS NOT NULL AND a.description_raw IS NOT NULL AND a.description_raw <> ''"
                      " AND julianday(a.delisted_at) < julianday(?) - ?")
        joined = "snap.jobs s JOIN arch.jobs a ON a.id = s.id"
        must_be_zero(one(f"SELECT count(*) FROM {joined} WHERE s.content_hash = ? AND NOT ({old_closed})",
                         TEXT_NOT_KEPT, newest, kept_days),
                     f"postings lost their text without being closed for more than {kept_days} days")
        must_be_zero(one(f"SELECT count(*) FROM {joined} WHERE s.content_hash <> ? AND ({old_closed})",
                         TEXT_NOT_KEPT, newest, kept_days),
                     f"postings closed for more than {kept_days} days still carry their text in the snapshot")
        must_be_zero(one("SELECT count(*) FROM snap.jobs WHERE content_hash = ? AND description_raw IS NOT NULL",
                         TEXT_NOT_KEPT),
                     "postings are marked as held without text and still carry one")
        must_be_zero(one(f"SELECT count(*) FROM {joined} WHERE s.content_hash <> ? AND "
                         "(s.description_raw IS NOT a.description_raw OR s.content_hash IS NOT a.content_hash)",
                         TEXT_NOT_KEPT),
                     "postings that kept their text do not carry the archive's text and hash")
        facts["live_with_text"] = one(
            "SELECT count(*) FROM snap.jobs WHERE delisted_at IS NULL AND description_raw <> ''")
        return facts, problems
    finally:
        con.close()


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        snapshot = _as_db(argv[1], work, "snapshot")
        archive = _as_db(argv[2], work, "archive")
        facts, problems = check_pair(snapshot, archive)
        print(f"snapshot: {snapshot.stat().st_size / 1e6:.1f} MB unpacked · archive: {archive.stat().st_size / 1e6:.1f} MB unpacked")
    print(f"postings {facts['rows']} · companies {facts['companies']} · newest verification {facts['newest_verification']}")
    print(f"closed more than {facts['kept_days']} days, text left out of the snapshot: {facts['text_left_out']}")
    print(f"live postings with their text in the snapshot: {facts['live_with_text']}")
    if problems:
        for line in problems:
            print(f"::error::{line}")
        return 1
    print("the snapshot is the archive without the text of old closed postings, and nothing else differs")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
