## North-star fit

**Reuses, before adding anything:**
- `lib/footprint.py` (marvin#1677) end-to-end — `ticket_footprint`, `pr_footprint`, `overlap`, `is_ignored` — exactly the module the PRD built for this. No new overlap logic.
- `generated_paths.rules_for(repo)` for the shared generated-files exclusion (same list the merge gate's JS side reads).
- The github-feed cache (`dashboard/webhook-server/github_feed_writer.js` → `~/.claude/logs/github-feed.json`, `repos[repo].prs.value` with `files,isDraft,headRefName,body,...`), the exact cache `lib/purpose_metrics.py:conflicting_prs` (marvin#1678) already reads for "no new GitHub calls." I reuse its staleness-raises-never-a-guess pattern rather than inventing a second one.
- `ticket_pipeline._unclaimed_ready_tickets`'s own existing skip-with-reason pattern (`print(f"{LOG_PREFIX} skip {repo}#{i['number']}: ...")`, already used for "work already exists" and review-findings drops) — the new check is one more filter in that same pipeline, not a parallel mechanism.
- `main_red.LABEL` and `owner_decisions.FOLLOWUP_LABEL`, the exact labels `_order_key` (lib/ticket_pipeline.py:904-920) already treats as "goes first, no matter what" — reused verbatim for "never held," so the two concepts can't drift apart.
- `sandbox_orchestration._branch_for` (already imported into ticket_pipeline.py as `_branch_for`) to exclude a ticket's own open PR/draft from its own overlap set — the same helper the review-findings check at line 207 already uses for the identical purpose.
- `lib/ticket_evidence.py`'s exact shape (`report(numbers, facts) -> {"<n>": {...}}`, a thin `__main__` CLI, consumed by `dashboard/electron/main/boards.js:getEvidence` with a TTL cache, merged into `board.js:buildBoard` as `evidenceByNumber`) — I give the pickup hold the same shape (`pickup_check.py report <repo>`, `boards.js:getPickupHolds`, a new `pickupHolds` param into `buildBoard`) instead of inventing a new IPC channel.
- `board.js:deriveColumn`'s existing note-append wrapper (lines 96-107, already used for "on hold, not blocking" / "closed as not planned, not blocking") for the "files unknown" flag, instead of a new UI element.
- `next_step.js:ticketStep`'s existing `column === 'blocked'` reason-matching cascade (`/^Sent back/`, `/^Pipeline failed/`, …) for the new reason text, and the Workshop's already-wired `onOpen`/`itemTarget` row-navigation for the PR link, instead of new navigation plumbing.

**Why this is the simplest sufficient approach:** the whole hold is computed fresh from live state every time it's asked (ticket body + the cached PR list + which issues currently carry a `claimed:*` label) — nothing is written to GitHub and nothing is persisted. That alone satisfies "clears on merge, close or new commits, never on a timer" (AC3) and the "force-pushed to different files" break-it case, for free, with zero new state to get stale or go out of sync.

**Where it spends/saves:** zero new GitHub calls (reads the feed file already on disk); one more linear pass over `ready` tickets and already-claimed issues per scan (O(ready × open_prs + ready × running)), same order of magnitude as the existing evidence-check pass it sits beside.

**Capability:** this is pure prevention infrastructure — it stops MARVIN from burning tokens on a build that's certain to conflict. It doesn't take any judgment away from the owner; it just stops wasted machine work and tells him why a ticket is waiting instead of silently looking "stuck."

**Where it runs:** inside the existing `ticket_pipeline.py` scan (Mini + MacBook, wherever the scan already runs) — no new machine, no new service.

One correction to the ticket's own framing: its "How we'll try to break it" item 1 ("two Macs scanning at once pick two tickets that overlap each other") is **not** solved by the footprint check itself — two never-yet-claimed ready tickets racing on two machines look identical to this check on both sides (neither is yet an open PR or a `claimed:` issue). It's resolved the same way it already is today: whichever machine's dispatch claims (labels) first wins, and the *other* machine's *next* scan sees that `claimed:` label and then holds its sibling as a "running build." I'm treating that as the real mechanism and testing it as such, not pretending the pure-function check closes the race within one scan.

## Tests to write first

**Ticket's own "How we'll try to break it" (lib/tests/test_pickup_check.py + test_ticket_pipeline.py):**
1. A ticket already claimed (`claimed:mac-mini`) whose files overlap a still-queued sibling causes the sibling to be held on the *next* read of `_unclaimed_ready_tickets` — the two-Macs race is bounded by claim-then-reread, not by the check alone (documents the correction above).
2. A PR that merged/closed between one check and the next simply drops out of the feed's open-PR list → recompute shows no overlap → hold clears, no special-case code needed.
3. A held ticket's blocking PR gets a new head with a different file list (simulated via a second feed snapshot) → the hold clears on the next read, never a timer.
4. A ticket labelled `main-red` (or `owner-decisions`) whose files overlap every open PR and every running build is still returned as ready — never held.
5. The feed cache missing, stale (older than the freshness threshold), or present-but-missing-this-repo → no ticket is held, and the reason is explicit ("PR cache stale/missing"), never a silent empty hold.

**Acceptance criteria:**
6. A ticket whose `## Files` overlaps an open PR's `files` (draft and non-draft both hold).
7. A ticket whose `## Files` overlaps a running build's own `## Files` (another issue carrying `claimed:*`).
8. `main-red` / `owner-decisions` tickets: never held even when fully overlapping (dup of #4, at the integration level too).
9. `_unclaimed_ready_tickets` logs the skip via the existing `LOG_PREFIX skip` stderr pattern, and `pickup_check.report(repo)` surfaces the same reason + the PR/run number for the Workshop.
10. `board.js:deriveColumnCore` turns a pickup-hold entry into `column: 'blocked'`, `reason` naming the PR, and a `waitsFor` field the Workshop can link; `relations_service.openTickets` and `next_step.ticketStep` pass it through to a distinct step (not the generic "Blocked").
11. Feed stale/missing at the dashboard layer too: `boards.js:getPickupHolds` failure → `{}`, board renders unaffected (mirrors `getEvidence`'s existing failure contract).

**Misuse the ticket's list didn't spell out:**
12. Empty/missing `## Files` section, and a section containing only prose or a `**` glob → `Footprint.unknown` → never held, but `report()` marks it `filesUnknown`, never silently treated as "overlaps everything."
13. Path traversal / absolute paths in `## Files` (`../../etc/passwd`, `/etc/passwd`) → already refused by `footprint.ticket_footprint`; confirm `pickup_check` never promotes a refused path into a match.
14. Malformed `github-feed.json` (not JSON, not an object, `prs.value` not a list, junk non-dict rows, 500-entry PR list) → no crash, no false hold, bad rows ignored.
15. A ticket never held against **its own** open PR/draft (review-findings and sent-back tickets keep their own in-flight branch) — via `_branch_for` exclusion; without this a resumed review-findings ticket would deadlock-hold itself forever.
16. Cross-repo isolation: an overlapping PR or claimed ticket in a *different* repo's feed entry must never hold this repo's ticket.
17. Repeats/idempotence: calling the check twice with identical inputs gives identical results and makes no GitHub call (pure read of the ticket body + the cache + already-fetched issues) — verified by asserting no `subprocess`/`gh` call fires for PR data during the check.
18. Multiple simultaneous blockers (two different running builds *and* an open PR all overlapping) are all reported, not just the first match.
19. A huge `## Files` section (hundreds of globs) still completes and returns a correct, deterministic result.

## Decisions

None needed — every open point in "What to build" and "How we'll try to break it" resolves to an existing pattern or label already in the codebase (`main-red`, `owner-decisions`, the feed cache, `ticket_evidence`'s report/cache shape). No design fork requires the owner's choice.

## Task List

1. **`lib/pickup_check.py` (new):** `_cached_open_prs(repo, feed_path=purpose_metrics.FEED_PATH, now=None)` — reads the github-feed cache for one repo's PR list, raising a clear, caught-upstream error on missing/stale/malformed (own freshness threshold, not the 26h daily-brief one); `held_for(ticket, issues, repo)` — excludes `main-red`/`owner-decisions`, excludes the ticket's own PR via `_branch_for`, computes `footprint.ticket_footprint` for the ticket, every open PR (from the cache) and every `claimed:*` issue in `issues`, and returns the first overlap found (PR or running build) or `None`; `report(repo, issues=None)` — CLI-shaped `{"<n>": {"waitsFor": {...}, "reason": "..."}}` / `{"<n>": {"filesUnknown": true}}`; a thin `__main__` (`pickup_check.py report <owner/repo>`) mirroring `ticket_evidence.py`'s.
2. **`lib/tests/test_pickup_check.py` (new):** tests 6, 7, 8 (unit level), 12, 13, 14, 15, 16, 17, 18, 19, and the stale/missing-cache cases from 5.
3. **`lib/ticket_pipeline.py`:** call `pickup_check.held_for` for each candidate in `_unclaimed_ready_tickets`, right before `ready.sort(key=_order_key)`, dropping held tickets with the existing `LOG_PREFIX skip` stderr message; any `pickup_check` failure degrades to "hold nothing" and never breaks the scan.
4. **`lib/tests/test_ticket_pipeline.py`:** integration tests 1, 2, 3, 4, 5, 9 using the existing `_issue(...)` + `issues=` injection harness, with a monkeypatched/fixture feed file.
5. **`dashboard/electron/main/boards.js`:** `getPickupHolds(repo)` cached CLI call to `pickup_check.py report`, mirroring `getEvidence`'s TTL-cache/failure-to-`{}` contract; wire into `loadBoard`.
6. **`dashboard/electron/main/board.js`:** new branch in `deriveColumnCore` (placed just before the `ready-for-agent` check) turning a `pickupHolds[number].waitsFor` entry into `column: 'blocked'` with the given reason and a `waitsFor` field on the card; extend `deriveColumn`'s note-append wrapper to append a "(files unknown — can't check for conflicts)" note when `filesUnknown` is set and the ticket is otherwise ready/backlog.
7. **`dashboard/test/board.test.js`:** tests 10 (deriveColumnCore + card shape) and the filesUnknown note-append case.
8. **`dashboard/electron/main/relations_service.js`:** `openTickets()` passes through `waitsFor` from the card, same as it already does for `blockedBy`.
9. **`dashboard/test/relations_service.test.js`:** passthrough test.
10. **`dashboard/src/lib/next_step.js`:** add a reason-matching branch in `ticketStep`'s `column === 'blocked'` cascade for the pickup-hold reason (same style as the existing `/^Sent back/` branch), carrying `waitsFor` into the step.
11. **dashboard tests for next_step.js:** step-shape test for the new branch.
12. **`dashboard/src/components/WorkshopTab.jsx`:** in the `waiting` section's `metaFor`, render a clickable reference to `item.ticket.waitsFor` using the row's existing `onOpen`/`itemTarget` navigation (same mechanism already wired for opening a linked PR/ticket).
13. **`dashboard/test/workshop_now.test.jsx` / `workshop_item.test.jsx`:** render test confirming the link navigates to the correct `{repo, pr}` target.
14. **CONTEXT.md:** document the pickup-hold policy (what holds, what never holds, how it clears) under the existing ticket-pipeline/merge-queue section, per the ticket's "Docs" line.