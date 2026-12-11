## North-star fit

**Reused patterns (file: function), not new machinery:**
- `lib/conflict_repair.py:read_failures` / `STATE_PATH` — the repair-log side's failure events, already timestamped per #1683. Its per-PR state (`state[key]["files"]`) already records the conflicted files at the time of the last failure, so attributing a PR's in-window failures to that file set needs no new storage — just a new field exposed from an existing parse.
- `lib/purpose_metrics.py:conflicting_prs` / `FEED_PATH` — the open-PR side's live conflict count, already reading the merge server's cached `github-feed.json` (`mergeable == CONFLICTING`) with the existing "producer Mac only, else raise on stale" rule. That cache's PR rows already carry `files` (`BOARD_PR_FIELDS`/full `gh pr list` fields in `github_feed_writer.js`), the same shape `footprint.pr_footprint` already consumes — no new GitHub call.
- `lib/footprint.py:is_ignored` + `config/footprint-ignore.json` — the one shared generated-files list, so a hotspot file list and the merge gate's shared-files check agree, per #1677.
- `lib/purpose_metrics.py:record_conflicting` — the exact idiom for "compute cheaply every day, persist once per period" (there: once per calendar day; here: once per ISO week). Reused directly for weekly idempotence instead of inventing a new cron trigger.
- `lib/box_runner.py:_maybe_propose_trust` — the exact idiom for "N happens in a row → file one proposal via `proposals.add`, remembered in my own small state so it's never filed twice, reset when the streak breaks." Reused for "file stays top 2 weeks running → one proposal."
- `lib/health_checks.py:check_conflict_repair` + `default_checks()` registration tuple, and `headroom_detail_with_growth` (an informational, always-computed-live addition folded into a check's detail) — the two existing styles for showing ranked/weekly data in Health.
- `lib/morning_brief.py:_conflicts`/`_conflict_line`/`default_sources` — the existing "one more brief source, tolerated if it raises" pattern.

**Correction to the ticket's own "Files" and "North-star fit":** the ticket lists only `lib/health_checks.py`, `lib/morning_brief.py`, `lib/proposals.py`, and says it needs "no new store beyond the weekly result." That's not quite right once the two data sources are read for real:
- The ranking/counting logic is genuinely new (nothing today counts conflicts *per file* — `conflicting_prs` counts PRs, `check_conflict_repair` counts failures, neither buckets by file). Three consumers (Health, the brief, and the 2-week proposal trigger) would need the same computation; duplicating it in `health_checks.py` and `morning_brief.py` would violate composability. This needs one new small deep module, not edits spread across the three listed files alone.
- `lib/proposals.py` itself needs **no edit** — it's called (`proposals.add`), never modified, matching its own "I am the only reader and writer, no second parser" charter.
- `lib/purpose_metrics.py` needs one small addition (a files-bearing variant of the conflicting-PR read) and `lib/conflict_repair.py` needs one additive field in `read_failures`'s output — both are existing modules being extended, not bypassed.
- One new state file is needed beyond "the weekly result" itself: a small streak file (file name, consecutive weeks, proposal id if filed) — mirroring `box_runner`'s own streak+proposed log, which is how "not filed twice" is enforced without re-scanning all proposals.

**Simplest sufficient approach:** a new `lib/conflict_hotspots.py` (the "deep module" the PRD itself calls for Footprint) holds: counting per file from the two sources, the weekly idempotent record+streak+auto-propose step, and rendering helpers. `health_checks.py` adds one new always-live check that calls it. `morning_brief.py` adds one new source/section gated to show only on a new ISO week. Nothing touches `proposals.py`.

**Resource cost:** no new GitHub calls (both sources are already-cached reads); the weekly write is one JSON read+write, same order of cost as `record_conflicting`. Runs on whichever Mac's sweep/brief-build fires, same as today's checks.

**More capable, not more passive:** this turns "architecture work should go where it stops the most conflicts" from the owner's own manual read of logs (as he did by hand on 2026-12-09) into a standing, measured answer — strictly in service of north star 4 (point refactoring at measured friction) using north star 1's cheapest possible means (existing caches, existing proposal flow).

## Decisions

<!-- marvin:decisions -->
### top-definition: What counts as "top" for the 2-weeks-running proposal trigger?
- [ ] A: Only the single #1-ranked file (strict - matches the ticket's singular "a file that stays top")
- [ ] B: Any file that appears in both weeks' top-5 lists (looser - catches persistent #2-#5 hotspots too)

### rename-tiebreak: Tie-breaking when two files have the same total count for the #1 spot
- [ ] A: Higher repair-log count wins ties (repairs are costlier than a live conflict)
- [ ] B: Alphabetical (deterministic, simplest)

## Tests to write first

Mirrors the ticket's "How we'll try to break it" plus the standard misuse sweep, against the real `conflict_repair.py` state format and a real `github-feed.json` shape (no mocks for either — both are read exactly as `check_conflict_repair`/`conflicting_prs` already read them in their own tests).

**Ticket's own cases:**
1. No conflicts recorded anywhere this week → the ranking is empty; Health says so in its detail text, never shows an empty table; the brief section is omitted or says "no conflicts this week," never an empty bulleted list.
2. A file in the shared ignore list (`config/footprint-ignore.json`, e.g. `package-lock.json`) appears in both the repair log's `files` and a conflicting PR's `files` → excluded from the ranking entirely.
3. A file renamed mid-week: an older repair-log failure recorded the old name, a newer one (same PR key, same `files` field — the current design already only stores the latest name) the new name → counted only under the new name, old name does not appear.
4. A proposal already exists (open, via `proposals.add`/the streak file already marked `proposed`) for the file that is top two weeks running → `record_weekly` files nothing a second time; a third, fourth week top still files nothing while the streak file says "already proposed for this streak."

**Misuse / adversarial cases the ticket's list didn't name:**
5. Empty, missing, or corrupt `conflict-repair.json` (malformed JSON, not a dict, missing/wrong field types) → repair-log side degrades to "can't read" (surfaced, never silently treated as zero, matching `read_failures`'s existing `ValueError` contract) while the open-PR side still computes.
6. Missing, stale (>`FEED_MAX_AGE_H`), or malformed `github-feed.json` → open-PR side raises/degrades per `conflicting_prs`'s existing contract; repair-log side still computes; overall ranking still returns whatever is available with a stated gap, never crashes the Health sweep (`guarded()`'s existing timeout/exception wrapper covers this, tested at the check level too).
7. This Mac is not the feed's producer → open-PR counts are zero/omitted for this Mac (matches `conflicting_prs`'s existing "only the producer counts" rule); repair-log counts (local, per-Mac) still show. Health's detail says which side is missing, not a misleadingly-low combined total.
8. A PR with 500+ files, several matching wildcard ignore patterns → counted correctly without quadratic blowup (exercises `footprint.is_ignored` at scale, same as #1677's own 500-file case).
9. The repair log's stored `files` list is empty (a repair failed before `conflicted_files()` found a target) → that PR's failures contribute to no file bucket, not dropped silently from the failure *count* shown elsewhere.
10. Two files tie for #1 in the same week → resolved deterministically per the `rename-tiebreak` decision, not by dict/set ordering.
11. The weekly record function (`record_weekly`) is called twice the same ISO week (brief rebuilt, Health swept again, both Macs' crons firing) → writes once, same idempotence test shape as `test_open_prs_conflicting.py`'s "record twice in a day."
12. The streak file itself is missing, empty, or corrupted → treated as "no streak yet" (first week seen), never raises into the Health sweep or the brief.
13. A file's rank-1 position is interrupted for one week (week 1 top, week 2 a different file top, week 3 back to the original file top) → streak resets to 1 at week 2, not treated as "2 weeks running" at week 3.
14. `proposals.add` raises (proposals dir unwritable, title collision loop exhausted) → the weekly record still completes and is written; the streak file does not fall out of sync with what was actually recorded (mirrors `box_runner._maybe_propose_trust`'s own try/except around `proposals.add`).
15. Concurrency: two Macs both running `record_weekly` for the same new ISO week at once → no duplicate weekly log lines, no duplicate proposal (the per-proposal file-locking `proposals.py` already provides via `inbox.locked`, plus the streak file write needs the same atomic-write discipline `proposals.py`/`inbox.py` already use).
16. A ticket/PR number appears in both the repair-log side and the open-PR side for the same file in the same week → the proposal names each PR once, not duplicated.

## Task List

1. **`lib/conflict_repair.py`**: add a `"files"` key to each event dict `read_failures()` returns (additive only; existing callers reading `"pr"/"at"/"reason"` are unaffected). Test: existing `test_conflict_repair*.py` assertions on event shape still pass; a new assertion checks `"files"` is present and reflects the PR's latest recorded conflict files.
2. **`lib/purpose_metrics.py`**: add `conflicting_pr_files(feed_path=None, now=None, here=None) -> dict[str, list[dict]]` (repo → list of `{"number", "files"}` for rows with `mergeable == "CONFLICTING"`), factored out of `conflicting_prs`'s existing feed-read/staleness/producer logic so there is one feed parser, not two. Test cases 2, 6, 7, 8 above target this.
3. **New `lib/conflict_hotspots.py`**: 
   - `count_files(repair_events, open_conflicts, rules) -> list[{"file", "repair_count", "open_count", "total", "prs": [...]}]`, sorted by total desc, ties broken per the `rename-tiebreak` decision, filtering through `footprint.is_ignored`.
   - `weekly_key(now) -> str` (ISO year-week).
   - `record_weekly(now=None, state_path=None, log_path=None, propose=proposals.add) -> dict`: idempotent per ISO week (pattern from `purpose_metrics.record_conflicting`); appends to a weekly JSONL log; updates/reads a small streak-state file (file name, consecutive weeks, `proposed` flag) per the `top-definition` decision; files one proposal via `proposals.add` when the streak hits 2 and `proposed` is still false, naming the blocking PR numbers; never lets a `proposals.add` failure corrupt the streak state (case 14).
   - CLI: `conflict_hotspots.py rank` / `conflict_hotspots.py record` (JSON out), matching `footprint.py`'s CLI style.
   - Tests: cases 1, 3, 4, 5, 9, 10, 11, 12, 13, 15, 16 above.
4. **`lib/health_checks.py`**: new `check_conflict_hotspots()` (always green/yellow informational, like `check_conflict_repair`'s shape) computing the live top-5 via `conflict_hotspots.count_files` against current repair-log + open-PR data; registered in `default_checks()`. Test: empty case (1), unreadable-log case (5/6/7), normal top-5 rendering.
5. **`lib/morning_brief.py`**: new source `_hotspots(now)` calling `conflict_hotspots.record_weekly(now=now)`; a `## Hotspots` (or folded into `## Today`) section rendered only when the call just wrote a new week's entry (same "only show once" gate idiom as the brief's own idempotent `write()`); omitted entirely (not an empty section) when there's nothing to show. Test: case 1 (no section, no empty list), a normal week showing top 5 with counts.
6. **Decisions resolved** (`top-definition`, `rename-tiebreak`) wired into `count_files`/`record_weekly` once the owner answers; until then, implement with the author's stated best-guess documented inline so review can override cheaply (A for both, per the ticket's singular phrasing and simplicity).
7. Update `CONTEXT.md`'s merge-queue/ticket-pipeline section with a short paragraph on the hotspot report, alongside the existing conflict-repair and open-PRs-conflicting entries, naming the new module and its two consumers.