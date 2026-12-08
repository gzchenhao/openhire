# Maintainer op card — weekly snapshot refresh

Two **GitHub Release assets** on the `v0.1.0` tag carry the public index. Neither is part of
the package.

| File | What it is | Who reads it |
|---|---|---|
| `openhire-archive.db.gz` | every public row with everything read about it | the weekly refresh starts from it; anyone who wants the full history |
| `openhire-index.db.gz` | the same rows in the same order, without the text of postings taken down more than 30 days before | every client (`ohp bootstrap`, the server's first start, the hosted endpoint) |

The snapshot is made from the archive, never the other way round. A database installed from
the snapshot has holes where old closed postings' text was, and `ohp snapshot-build` refuses
to build from it.

**Cadence: once a week, automatically.** `.github/workflows/refresh-snapshot.yml` runs every
Monday 06:10 UTC (and on demand via Actions → *Refresh index snapshot* → Run workflow). It
downloads the archive, re-seeds the roster, reads every public board **once** with the
**free heuristic** extractor, builds both files, uploads the archive and then the snapshot
under the same filenames, and checks the published pair against each other
(`scripts/published_pair_check.py`). It holds **no secrets** — only GitHub's automatic per-run
token, scoped `contents: write` — so there is nothing to rotate and nothing that can expire. A
failed run emails the repo owner through GitHub's default notification;
`ohp ingest --all --fail-over 10` makes a crawl that loses more than 10 boards exit non-zero
rather than publish a gutted index quietly.

**Rebuild without reading any board.** Run the workflow with `publish_only` ticked (or
`gh api -X POST repos/gzchenhao/openhire/actions/workflows/refresh-snapshot.yml/dispatches -f ref=main -F 'inputs[publish_only]=true'`).
It starts from the archive, runs the offline steps (tag repairs, `ohp text-rules`), builds and
publishes both files. Use it after a release that changes what the stored answers are
computed from (`pipeline/extract.py`), or after uploading an enriched archive by hand: no
employer's system is asked for anything.

The manual steps below remain the fallback (CI down, or an urgent refresh) — and are still
the ONLY way to publish LLM-extracted skills, which is a local-only pass (see *What CI cannot
do* at the bottom).

Both files contain ONLY `companies` + `jobs`. `ohp snapshot-build` refuses to build if any
user-state (watches/applications) would leak in — you cannot accidentally publish user data.

## Steps (≈5 min)

Run from the repo root, in the project venv (`.venv\Scripts\activate`).

```powershell
# 0. Work on the ARCHIVE, in a database of its own, not on your everyday index (which was
#    installed from the snapshot and cannot be built from).
$env:OPENHIRE_DATABASE_URL = "sqlite+pysqlite:///C:/openhire/work/archive.db"
ohp bootstrap --force --yes --snapshot-url https://github.com/gzchenhao/openhire/releases/download/v0.1.0/openhire-archive.db.gz

# 1. (Optional) Refresh it from the live public ATS (free; heuristic is fine). Skip this when
#    the weekly run already read the boards this week: one read a week is what a board is owed.
#    IMPORTANT: force the heuristic. OPENHIRE_EXTRACTOR defaults to "auto", which picks
#    DeepSeek whenever DEEPSEEK_API_KEY is set (.env) — i.e. a paid re-extraction of every
#    changed JD. The snapshot does not need it.
$env:OPENHIRE_EXTRACTOR = "heuristic"
ohp ingest            # one-shot; `--daemon` is the looping variant

# 2. Store what a search filters on in each posting's text (level, years asked for, hiring
#    track, open to new graduates). Free and idempotent; only rows whose stored answer is
#    missing or out of date are read. Without it the snapshot still answers correctly, but a
#    search on those filters reads every description again (minutes instead of a second).
ohp text-rules

# 3. Build both files (dist/openhire-index.db.gz and dist/openhire-archive.db.gz; validates
#    zero user-state).
ohp snapshot-build --out dist/openhire-index.db.gz

# 4. Confirm the summary: two files, "零用户态校验通过".
#    If it errors ERR_SNAPSHOT_REDLINE, STOP — either user data leaked, or this database
#    came from the snapshot and not from the archive; do not upload.
```

## Upload to the Release

`--clobber` overwrites in place, so the **filenames stay identical** (the bootstrap URL is
fixed). **The archive first**: the next weekly run starts from it, so whatever you changed
(LLM-extracted skills, say) has to be in it, or the next run publishes a snapshot without it.

```powershell
gh release upload v0.1.0 dist/openhire-archive.db.gz --clobber --repo gzchenhao/openhire
gh release upload v0.1.0 dist/openhire-index.db.gz --clobber --repo gzchenhao/openhire
python scripts/published_pair_check.py dist/openhire-index.db.gz dist/openhire-archive.db.gz
```

Then verify:

1. `gh release view v0.1.0 --repo gzchenhao/openhire --json assets` → `updatedAt` of both is today.
2. `curl -sIL <SNAPSHOT_URL>` (the URL in `src/openhire/config.py`) → `HTTP 200` and a
   `Last-Modified` of today.
3. Sanity-check as a user would: in a throwaway dir, `OPENHIRE_DATABASE_URL=…/tmp.db ohp bootstrap`
   and confirm it downloads + reports a low "龄 N 天".

## What CI cannot do (why the manual pass still exists)

- **LLM extraction.** CI is deliberately key-free, so it runs the heuristic extractor. Jobs
  whose JD changed since the last snapshot come back with heuristic skills until the next
  local pass. Run the enrichment on your own machine, where the key lives in `.env`, **on the
  archive database of step 0**:

  ```powershell
  ohp extract-role-family --backend deepseek --ceiling 15   # role_family for the NULL rows
  ohp extract-rebuild --backend deepseek --ceiling 15       # skills for every job no LLM has touched
  ```

  DeepSeek bills by time of day, and both commands refuse to run in its full-price hours
  (weekdays 09:00-12:00 and 14:00-18:00 Beijing time, padded by 30 minutes on each side;
  `src/openhire/pipeline/pricing.py`, since 0.8.27). A run that crosses into those hours
  stops at the next batch with its progress saved. Run them in the evening or at the
  weekend. GLM (`--backend glm`) still works but the plan was not renewed in 2026-09.

  Then build + upload both files with the steps above, so the enriched data reaches users
  and survives the next weekly run. Roughly monthly is enough; CI keeps freshness up in
  between.
- **Chinese (Beisen) boards, if the runner cannot reach them.** GitHub runners sit outside
  China. The crawl's own log says which boards answered. An unreachable board is NOT
  destructive: the crawl records a failure and the existing jobs stay in the index, passing
  out of "live" after 30 days without a sighting. If CN stays unreachable from CI, refresh
  those tenants locally (on the archive database) with `ohp ingest -c unitree -c galaxea …`.

## Notes
- 2026-12-08 data: the snapshot is 50 MB gzipped (263 MB unpacked), the archive 68 MB
  (379 MB). The snapshot grows with the number of live postings; the archive grows by about
  10 MB a month. Both are well within a Release asset (2 GB).
- If you rev the package version, cut a new Release tag and update `OPENHIRE_SNAPSHOT_URL` to
  point at that tag (or keep a stable `latest`-style tag for the asset).
- Never commit `dist/` or `*.db.gz` (already in `.gitignore`).
