## North-star fit

Reuses, before adding anything new:
- **`lib/footprint.py`** (marvin#1677, merged) for every path/overlap computation — `ticket_footprint(body)`, `pr_footprint(pr)`, `overlap(a, b, rules)`, and the shared `config/footprint-ignore.json` / `generated_paths.rules_for(repo)` it already reads. No new overlap logic gets written; this ticket is purely footprint's first real caller.
- **`lib/ticket_pipeline.py:_unclaimed_ready_tickets`**'s existing skip-with-reason pattern (lines 198–226, the "work already exists" filter): same shape — compute per ticket, `print(f"{LOG_PREFIX} skip/hold ...")`, drop from `ready`. The new hold is one more filter stage in that same function, not a parallel mechanism.
- **`lib/ticket_pipeline.py:_order_key`**'s exact predicates for "main-red" (`"main-red" in names`) and "owner-answer work" (`"owner-decisions" in names`) — reused verbatim as the never-held set, rather than inventing new category logic.
- **`lib/ticket_pipeline.py:_LAST_FACTS`** / `_close_shipped`'s cross-call-same-process reuse pattern: a new `_LAST_HELD` module dict, populated as a side effect of `_unclaimed_ready_tickets`, read immediately after in the same process — exactly how `ticket_queue.py` already reuses `_LAST_FACTS` without a second GitHub read.
- **`lib/ticket_queue.py:build_queue`/`current()`**'s existing JSON-over-`execFile` bridge (`dashboard/electron/main/queue.js` already spawns `ticket_queue.py` and feeds its output into `workshop_feed.js`) — extended with one more key (`held`), not a new bridge.
- **`dashboard/src/lib/next_step.js`**'s existing `openBlockers`/`waitingOn` → `step('nobody', ..., 'waiting')` pattern (board.js's own "Blocked by #N" rendering) — the new "waits for #N (same files)" row reuses that exact shape instead of inventing a new section or verb.
- **`lib/main_red.py`**'s `LABEL = "main-red"` and `owner_decisions.py`'s `owner-decisions` label are read, never redefined.

No GitHub webhooks exist in this repo (confirmed: no `X-GitHub-Event`/signature handling anywhere) — "events already received" in the ticket means the scan's existing polling (`gh_etag_cache`, cheap ETag reads; `gh pr list` per scan) already reflects a PR's current files/state every time it runs. The simplest sufficient design is therefore **to recompute the hold fresh at every scan from live GitHub state, never persist it** — exactly like `board.js`'s `deriveColumnCore` never stores "blocked", it just re-derives from the current open-PR/issue list each time. This gives "clears on merge, close or new commits, never on a timer" for free: a merged/closed PR drops out of `gh pr list`'s open set next scan, and new commits change `files` next read. No sticky state, no SHA tracking, no extra store to go stale.

Token/compute cost: one extra `gh pr list --json number,title,url,isDraft,files` per repo per scan (the scan already runs hourly; the dashboard's on-demand `ticket_queue.py` call already costs a full repo read today). No new machine, no new process — runs inside the existing scan on whichever Mac runs it (`mac-mini-1`/`macbook-pro-1`, unchanged).

Leaves the user more capable: Gil sees *why* a ticket hasn't started ("waits for #1710 (same files)") instead of a silent gap in the queue, with a link he can click straight to the blocking PR — this is north star 3 (the real reason, not "stuck") applied to pickup instead of only to review/merge.

## Decisions

None needed. Every open point resolves from an existing pattern already in the codebase (the main-red/owner-decisions predicates, the footprint API, the recompute-not-persist architecture used elsewhere for "blocked"). Two implementation calls I made myself, noted rather than asked:
- **Running-build footprint source**: compared using the running ticket's own declared `## Files` section (via `ticket_footprint`), not a live git diff — the scan has no checked-out clone for every dispatchable repo, so a git-based footprint isn't available at pickup time. This is the same limitation `footprint.py`'s own `pr_footprint` already documents (falls back to `unknown` without a clone).
- **The "cycle" attack** ("a ticket waiting on a PR that itself waits on this ticket's PR") can't structurally occur in this ticket's scope: a hold only ever points from a not-yet-started ticket to a PR or run that already exists, so the "waits for" edge only ever points backward in time — there's no PR yet for the held ticket that something else could wait on. I verified this with a test (below) rather than adding cycle-detection code that has nothing to detect.

## Tests (written first)

In `lib/tests/test_footprint.py` (none — footprint.py's own overlap/ignore logic is already tested by #1677; no change to that module).

In `lib/tests/test_ticket_pipeline.py`, new tests for the new hold stage in `_unclaimed_ready_tickets` (mirroring `_issue()`/`_mock_github_response` fixtures already in that file):

1. `test_ticket_overlapping_an_open_pr_is_held_with_its_number_and_title` — ready ticket's `## Files` names a path also in an open PR's `files`; held, not dispatched, recorded in `_LAST_HELD` with `{kind: "pr", number, title, url}`.
2. `test_ticket_overlapping_a_running_build_is_held_with_its_number` — `_live_runs()` returns another (repo, number) whose own issue body's `## Files` overlaps; held with `{kind: "ticket", number}`.
3. `test_no_overlap_is_not_held` — disjoint file sets, ticket stays in `ready`.
4. `test_main_red_ticket_is_never_held_even_on_overlap` — `main-red` label present, overlapping files, still dispatched.
5. `test_owner_decisions_ticket_is_never_held_even_on_overlap` — `owner-decisions` label present, overlapping files, still dispatched.
6. `test_ticket_with_no_files_section_is_not_held_but_is_flagged` — empty/missing `## Files` (→ `Footprint.unknown`); stays in `ready`, logged as flagged (stderr, `LOG_PREFIX`), not silently "touches nothing".
7. `test_ticket_with_everything_glob_files_section_is_not_held_but_is_flagged` — `## Files\n*` (the `_EVERYTHING` case) behaves the same as case 6, not as "overlaps everything".
8. `test_stale_pr_cache_holds_nothing_and_says_why` — `gh pr list` fails/times out/returns unparseable JSON; no ticket held on a guess, a `LOG_PREFIX` line names why, dispatch proceeds as if no PRs were open.
9. `test_empty_pr_cache_is_not_confused_with_a_stale_one` — `gh pr list` succeeds with `[]` (genuinely no open PRs); nothing held, no "stale" warning logged.
10. `test_two_ready_tickets_overlapping_each_other_only_one_holds_the_other` — two tickets with overlapping declared footprints and neither running yet: before either is picked up neither is a "running build", so this scenario can't itself cause a hold this scan (both dispatch); the *following* scan sees the first as a running build and holds the second — written as two sequential calls to `_unclaimed_ready_tickets`, proving no mutual deadlock and no double-dispatch (ties the PRD's "two Macs pick two overlapping tickets" scenario to the scan-lock-protected, single-dispatch-per-scan invariant already in `_scan`/`_dispatch_one`, rather than inventing new locking).
11. `test_force_pushed_blocking_pr_touching_different_files_clears_the_hold` — same ticket, second call to `_unclaimed_ready_tickets` with the PR's `files` now disjoint (simulating force-push); no longer held — proves the recompute-not-persist design satisfies "never a timer".
12. `test_blocking_pr_merged_clears_the_hold` — second call with that PR absent from the (now-closed) open list; no longer held.
13. `test_generated_files_are_excluded_from_the_overlap` — both footprints only share a `config/footprint-ignore.json` pattern (e.g. `VERSION`); not held (proves it reuses `footprint.overlap`'s ignore-list wiring, not a fresh regex).
14. `test_review_findings_ticket_is_unaffected_by_the_hold_check` — existing review-findings validation (lines 228–279) still runs and still drops/keeps correctly when combined with a hold candidate (regression guard: the new stage must not reorder or swallow that existing filter).
15. `test_a_cycle_through_blocked_by_cannot_arise_from_the_footprint_hold` — documents/asserts the Decisions-free call above: a ticket held for file-overlap and also carrying an unrelated `Blocked by #N` dependency never produces a self-referential wait (the two mechanisms stay independent; no new shared state to cycle through).

In `lib/tests/test_ticket_queue.py`:

16. `test_held_tickets_appear_in_current_with_their_reason_and_link` — `ticket_pipeline._unclaimed_ready_tickets` stubbed to populate `_LAST_HELD`; `ticket_queue.current()`'s `held` list carries `{repo, project, number, title, waits_for: {kind, number, title, url}}`.
17. `test_no_held_tickets_is_an_empty_list_not_missing_key` — `held` key always present, `[]` when nothing is held (keeps `workshop_feed.js`'s `EMPTY` defaulting simple).
18. `test_a_repo_whose_held_read_fails_does_not_hide_other_repos_held_tickets` — mirrors `test_a_project_that_cannot_be_read_does_not_hide_the_others`.

In `dashboard/test/` (new or extended `next_step.test.js` — need to confirm exact existing test file name during implementation; `next_step.js` currently has no co-located test file found by this search, so check for `dashboard/test/next_step.test.js` first):

19. `test_a_held_ticket_shows_waits_for_number_same_files_in_the_waiting_section` — `ticketStep` given `ctx.held` map → `step('nobody', 'Waits for #N (same files)', 'waiting')`, with a `url` the row can link to.
20. `test_a_held_ticket_is_not_simultaneously_shown_as_next_or_ready` — held wins over the `queued`/`ready-for-agent` fallback (ordering regression guard, since the Python side already excludes it from `ready`/`queue`, but a stale/duplicate board read must not let the label-based fallback show it as "Ready").
21. `test_workshop_feed_reads_sources_carries_the_held_list_through_on_queue_success_and_keeps_the_previous_one_on_failure` — mirrors the existing `queue.value.error` handling in `workshop_feed.js:readSources`.

In `dashboard/test/` for `queue.js` (existing `polling_guard.test.js` or a new `queue.test.js`):

22. `test_get_queue_passes_through_held_defaulting_to_empty_array` — mirrors the existing `queue`/`running` defaulting in `getQueue`.

## Task List

1. `lib/ticket_pipeline.py`: add `_open_pr_footprints(repo)` — one `gh pr list --repo <repo> --state open --json number,title,url,isDraft,files` call, returns `(list_of_{number,title,url,footprint}, error_or_None)`; a failure/unparseable body returns `([], reason)`, never raises.
2. `lib/ticket_pipeline.py`: add `_held_by_overlap(repo, ready, issues, live_runs)` — for each ticket in `ready` not labelled `main-red` or `owner-decisions`: compute `footprint.ticket_footprint(ticket["body"])`; if `unknown`, keep + log flagged; else check overlap against each open PR's footprint (skip entirely, logging why, if the PR read failed), then against each other same-repo `live_runs` ticket's own declared footprint (skipping itself and unknown ones); return `(kept, held)` where each held row is `{number, title, waits_for: {kind: "pr"|"ticket", number, title, url?}}`. Use `generated_paths.rules_for(repo)` for the ignore rules, same as `footprint.py`'s own CLI.
3. `lib/ticket_pipeline.py`: add module-level `_LAST_HELD: dict[str, list[dict]] = {}`; wire `_held_by_overlap` into `_unclaimed_ready_tickets` right after the review-findings filter (before `ready.sort(key=_order_key)`), replacing `ready` with the kept list and recording `_LAST_HELD[repo] = held`.
4. `lib/ticket_pipeline.py`: add `held_tickets(repo: str = REPO) -> list[dict]` returning `list(_LAST_HELD.get(repo, []))`.
5. `lib/ticket_queue.py`: add `held_queue(repos, held)` (mirrors `build_queue`'s per-repo try/except-and-skip shape); wire it into `current()` so it runs right after `current_queue()`'s `_unclaimed_ready_tickets` call for each repo, reusing `_LAST_HELD` rather than recomputing; add `"held": held_queue(...)` to the returned dict.
6. `dashboard/electron/main/queue.js`: pass through `r.held || []` in `getQueue`'s success path alongside `queue`/`running`.
7. `dashboard/src/lib/workshop_feed.js`: add `held: []` to `EMPTY`; in `readSources`, read `queue.value.held` the same way `queue`/`running` are read today (success → assign, failure → keep previous via the existing `queue` failure branch, no new failure category needed since it's the same source call).
8. `dashboard/src/lib/next_step.js`: build a `heldByKey` Map (`key -> waits_for`) from `sources.held` inside `buildNow`; pass it through `ctx`; in `ticketStep`, add a check for `ctx.held?.get(key)` — placed after the `held` GH-label check (line 100) and before the `live`/`queued` checks — returning `step('nobody', \`Waits for ${waitsForLabel(waits_for)} (same files)\`, 'waiting')` with the blocking PR/ticket's `url` carried through for the row to link (small helper `waitsForLabel({kind, number}) => kind === 'pr' ? \`PR #${number}\` : \`#${number}\`\`, matching `prLabel`'s style in `board.js`).
9. `dashboard/src/components/WorkshopItem.jsx` (or wherever the 'waiting' section's reason text is already rendered via `step.verb`): confirm the new verb string renders with a clickable link to `waits_for.url` the same way an existing PR reference does — add the link wiring only if the current waiting-row renderer doesn't already linkify from `step.verb` text (check during implementation; no separate row type needed since this reuses the existing 'waiting' section).
10. `CONTEXT.md`: add a short entry under the ticket-pipeline/merge-queue section documenting the new pickup-overlap hold (what it checks, that it recomputes every scan rather than persisting, the main-red/owner-decisions exemption, and the Workshop's "Waits for #N (same files)" row) — the doc note PRD #1676 asks for and that #1677's merge didn't add.
11. Write tests 1–22 above first (red), then implement 1–9 to turn them green, then run the full Python (`lib/tests/`) and dashboard (`dashboard/test/`) suites before considering this done, per the full-suite-before-merge rule.