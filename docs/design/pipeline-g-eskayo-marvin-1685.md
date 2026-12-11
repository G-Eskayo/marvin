## North-star fit

**Reuses before adding anything new:**
- `conflict_repair.STATE_PATH`/state shape (`lib/conflict_repair.py:36,298-322`) — each entry already carries `files` (last known conflicting files) and `history` (list of failure timestamps, capped at `HISTORY_MAX`). No new repair-log store; I read the existing one.
- `conflict_repair.conflicted_files(clone, base, head)` (`lib/conflict_repair.py:62-69`) — the exact, cheap (`git merge-tree`, no checkout) way to get a PR's real conflicting files, already built for this purpose.
- `conflict_repair.where(repo)` (`lib/conflict_repair.py:47-59`) for each project's clone/base.
- `ticket_agents.board_repos()` (`lib/ticket_agents.py:605-607`) for the repo list, instead of `morning_brief.REPOS`'s hardcoded 3 — hotspots are pipeline-wide (north star 5), not just the brief's subset.
- The `gh pr list --json ...,mergeable,...` + filter-to-`CONFLICTING` pattern already used in `ticket_pipeline._requeue_conflicted_prs` (`lib/ticket_pipeline.py:491-538`).
- `footprint.is_ignored(path, rules)` + `generated_paths.rules_for(repo)` (`lib/footprint.py:63-69`, `config/footprint-ignore.json`) for "excluded via the shared list" — exactly the mechanism the ticket names.
- The proposals flow as-is: `proposals.add()`/`proposals.load_all()` (`lib/proposals.py:112-200`) — no schema change; the hotspot file path goes in the existing optional `technical` field as a stable first line, used for de-dup matching.
- The **reactive-trigger-on-existing-sweep** pattern already used for disk first aid: `health_checks.react_to_low_disk` and `react_to_worktree_pileup` (`lib/health_checks.py:2257-2346`), each stamped to run at most once per interval, called from `_cli()` (`lib/health_checks.py:2398-2402`). I add `react_to_conflict_hotspots()` alongside them instead of a new launchd/cron job — reuses the sweep's existing cadence as the weekly trigger (no new scheduler, no Core-area change).
- The "producer/primary only" guard pattern (`purpose_metrics.conflicting_prs`'s `out["producer"]`, `morning_brief._is_mini()`) — the weekly compute + any proposal-filing runs only on the primary Mac, so two Macs never double-compute, double-file a proposal, or race-write the same weekly-result file.
- The "once per period, idempotent" idiom from `purpose_metrics.record_conflicting` (`lib/purpose_metrics.py:208-241`) — the weekly entry is written once per ~7 days; a second trigger inside the window is a no-op.
- `morning_brief._conflict_line`/`_conflicts` (`lib/morning_brief.py:298-316`) as the template for a new, analogous `_hotspot_line`/`_hotspots` source and its slot in `## Today`.

**One new file:** `lib/conflict_hotspots.py` (plus its test file). The ticket's `Files` list didn't name it, but three consumers (Health, brief, proposals) need the same ranking logic, and PRD #1676's sibling ticket #1677 established exactly this pattern (a small, focused, reusable module — `footprint.py` — rather than duplicating logic into each consumer). Putting ranking logic inside `health_checks.py` would make `morning_brief.py` and `proposals.py` import a health-check module for unrelated data, which is backwards composability. This is the only new module; the **one new store** is the weekly result file itself (`~/.claude/logs/conflict-hotspots.jsonl`), as the ticket's own north-star fit says.

**Simplicity:** no new cron/plist, no new scheduler, no second data store, no GitHub-call budget beyond one `gh pr list` per board repo (already paid by the existing pipeline scan) run once a week, plus `merge-tree` calls (local, free) only for PRs GitHub already reports as `CONFLICTING`.

**Cost:** the expensive part (iterating repos, `gh pr list`, `merge-tree`, possible `gh issue create`) runs once every ~7 days, on the primary Mac only, piggybacked on a sweep that already runs. The Health card itself is a cheap read of the last JSONL line.

**Phone-OS direction:** neutral — a Health card + brief line, same surfaces everything else uses.

**More capable, not more passive:** turns "I think WezTerm/Workshop are hot" into a measured, named, weekly-refreshed list with PR numbers, and auto-drafts (never auto-files without the existing proposals review flow) a proposal only after 2 weeks of evidence — architecture effort gets redirected by data, Gil still decides whether to act on a proposal.

## Decisions

A `## Decisions` block will be added to the PR for the owner to answer (format per `docs/agents/decisions-format.md`):

```
<!-- marvin:decisions -->
### hotspot-streak-definition: What counts as "top" for the 2-weeks-running proposal trigger?
- [x] Recommended: a file in the **top 5** in both of the last two weekly rankings
- [ ] Stricter: a file ranked **#1** in both of the last two weekly rankings

### hotspot-score-formula: How should the two counts combine into one ranking number?
- [x] Recommended: **sum** — repair-log failures in the last 7 days + open PRs conflicting on it right now
- [ ] Keep them separate and rank by **repair-log failures only** (open conflicts shown, not scored)
- [ ] Keep them separate and rank by **open conflicts only** (repair failures shown, not scored)
```

## Tests to write first

From "How we'll try to break it":
1. **No conflicts in the week** → the weekly record's `top` is `[]`; Health says "No conflicts in the last 7 days" (never an empty table/blank card); the brief's hotspot line is omitted or says the same, never a dangling heading.
2. **Generated files excluded** → a file matching `config/footprint-ignore.json` or a repo's `generated_paths.rules_for()` never appears in the ranking even if it has repair failures and open conflicts.
3. **A file renamed during the week** → a repair-log entry naming the old path, when the old path no longer exists at the repo's current base tip but git can follow the rename, is counted under the new name; one combined count, not two separate rows.
4. **A proposal already open for a file** → calling the proposal-filing step twice for the same streaking file files exactly one proposal; a second run is a no-op (checked via the `technical` field's "Hotspot file: <path>" marker among proposals with `status.state == "open"`).

Misuse the section didn't list, added per the adversarial-TDD requirement:
5. **Bad/empty/corrupt input:** `conflict-repair.json` missing (0 failures, green, not an error) vs present-but-not-JSON (yellow "couldn't measure", never counted as 0) — mirrors `conflict_repair.read_failures`'s existing missing-vs-corrupt split.
6. **Empty/missing weekly log** (`conflict-hotspots.jsonl` doesn't exist yet): Health shows "not computed yet" (informational, not red/yellow); brief omits the section; proposal-filing finds no streak (needs ≥2 entries) and does nothing.
7. **Huge/malformed `## Files` or feed data:** a PR with 500 files reported `CONFLICTING` by GitHub — `conflicted_files()` already bounds this (merge-tree, not per-file calls); a malformed `gh pr list` JSON payload for one repo must not abort the other repos' ranking (per-repo try/except, partial results still rank).
8. **Each dependency failing:**
   - `gh pr list` fails/times out for one board repo → that repo's open-conflict contribution is skipped (not a crash), noted, other repos still counted.
   - A project with no local clone (`conflict_repair.where()` returns `(None, base)`) → its conflicting PRs are skipped, not crashed on.
   - `proposals.add()` raising `ProposalError` (e.g., `gh issue create` fails) → the weekly record and Health/brief are unaffected; only that file's proposal fails, logged, not retried every sweep until the next week's streak check.
9. **Repeats / concurrency:** two Health sweeps firing minutes apart on the same Mac (crash/restart) → `record_weekly()`'s "already have an entry for this ~7-day window" guard means the second call is a no-op, never a duplicate JSONL line or a duplicate GH issue.
10. **Wrong machine / permissions:** the weekly compute+file-proposals reaction must be a no-op on a non-primary Mac (mirrors `morning_brief._is_mini()` / `purpose_metrics.conflicting_prs`'s `producer` guard) — never computed twice, never two Macs racing to write the same log file or file the same proposal.
11. **Stale state:** a repair-log entry whose `history` times are all older than 7 days contributes 0 to this week's ranking (only `failures_since`-equivalent filtering counts); an open PR that *was* `CONFLICTING` last week but is `MERGEABLE` now contributes 0 open-conflict count this week even if it's still in the repair log's `files`.
12. **A person's mistake:** a ticket/PR with a `## Files` section containing a path-traversal or `**` glob must not pollute the ranking (reuse `footprint`'s existing refusal behavior — not directly exercised here since this ticket reads PR/repair-log file lists, not ticket `## Files`, but the exclusion-list check must still apply the same normalisation `footprint.is_ignored` uses).
13. **Namespacing:** two different repos with a same-named file (e.g. `package.json` in `marvin` and in `clarity-captions`) must rank as two separate entries, never merged into one count.

## Task List

1. `lib/conflict_hotspots.py` (new): rename-aware repair-log counter (reads `conflict_repair.STATE_PATH` entries' `files`+`history`, 7-day window, resolves a vanished old path via `git log --follow --diff-filter=R` against the repo's current base when possible, falls back to the stored path), open-PR-conflict counter (`ticket_agents.board_repos()` → `gh pr list --json ...,mergeable,...` → `CONFLICTING` rows → `conflict_repair.where`/`conflicted_files`), combined per-`(repo, path)` ranking with the shared ignore list applied, sorted by the Decision's chosen formula.
2. `conflict_hotspots.record_weekly(now)`: primary-Mac-only, idempotent per ~7-day window, appends one line to `~/.claude/logs/conflict-hotspots.jsonl` (`{"at", "top": [...]}`), returns the entry only when freshly written (`None`/unchanged on a no-op call).
3. `conflict_hotspots.latest()` / `streak()`: read the last one/two entries; `streak()` implements the Decision's top-5-vs-top-#1, 2-entries-running rule.
4. `conflict_hotspots.file_proposals(now)`: for each streaking `(repo, path)` not already backed by an open proposal (de-dup via the `technical` field's "Hotspot file: repo path" marker), call `proposals.add()` naming the PRs that blocked on it (from the current week's `prs` list), `north_star=4`, `source="conflict-hotspots"`.
5. `lib/tests/test_conflict_hotspots.py`: all tests listed above.
6. `lib/health_checks.py`: add `check_conflict_hotspots()` (reads `conflict_hotspots.latest()`; green with top-5 or "no conflicts" wording; yellow "couldn't measure" on a corrupt log; informational "not computed yet" when the log doesn't exist), register it in `default_checks()` next to `pipeline:conflict-repair`; add `react_to_conflict_hotspots()` next to `react_to_low_disk`/`react_to_worktree_pileup`, wired into `_cli()`.
7. `lib/morning_brief.py`: add `_hotspots()` source (returns `conflict_hotspots.latest()` only when its `at` is within the last 24h, i.e. the day it was freshly computed) and `_hotspot_line()`; wire into `default_sources`, `_SOURCE_NAMES`, and the `## Today` section in `render()`.
8. Update tests for `health_checks.py` and `morning_brief.py` (new check in `default_checks()` list assertions if any exist; new source/line in brief-rendering tests) so existing coverage doesn't regress.
9. Add the `## Decisions` block to the PR body per `docs/agents/decisions-format.md`.