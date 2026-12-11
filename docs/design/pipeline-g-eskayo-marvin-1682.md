Good, I have everything I need. Here is the plan.

## North-star fit

Reuses, not rebuilt:
- **`lib/footprint.py`** (`ticket_footprint`, `pr_footprint`, `git_footprint`, `overlap`, #1677, already merged) — the one overlap primitive. Nothing new is invented for "do two file sets collide."
- **`lib/ticket_evidence.py:gather`** — the exact facts object (`facts["prs"]`, open PRs, one `gh pr list` call) the scan already fetches every run via `ticket_pipeline._evidence_facts`. Adding `files` to that same `--json` field list costs no new GitHub call (ticket's own stated constraint, carried over from #1677).
- **`lib/ticket_pipeline.py:_unclaimed_ready_tickets`**'s existing skip-with-reason shape (lines 221-226, "work already exists") — the new hold is one more `continue` + one more `print(f"{LOG_PREFIX} ...")` in the same loop, not a new control path.
- **`_order_key`**'s existing `main-red` / `owner-decisions` label checks (`lib/ticket_pipeline.py:904-919`) — reused verbatim as the never-held set, rather than inventing a new label.
- **Workshop reason plumbing**: `dashboard/electron/main/boards.js:getEvidence` (CLI cache, 5 min TTL) → `dashboard/electron/main/board.js:deriveColumnCore`/`buildBoard` (`evidenceByNumber` → reason text) → `dashboard/src/lib/next_step.js:ticketStep`'s `t.column === 'blocked'` regex branches. The new hold reuses this whole chain (new CLI, same cache/wiring shape, one more regex branch), not a new display mechanism.
- **`sandbox_orchestration._branch_for`** (already imported in `ticket_pipeline.py`) to exclude a ticket's own PR from the pool it's checked against.

Simplest sufficient approach: no new persistent "held" state, no label, no timer. The hold is computed live from the same GitHub facts the scan already reads each run, the same way "work already exists" is — so it "clears" simply by the next read reflecting current PR state (merge/close/new-commits), never by an expiry.

Token/compute cost: one field added to an existing `gh pr list --json` call (bigger response, not an extra call); the overlap comparison itself is in-process set/glob matching already proven in #1677, bounded by open-PR count (~60), cheap.

Phone-OS direction: neutral — this is pipeline hygiene, not user-facing capability.

User capability: the owner stops reviewing PRs that can't merge and stops paying tokens for builds that are doomed to conflict; this is pure waste removal (north star 1), and it makes the real reason visible instead of "stuck" (north star 3). No automation here removes anything the owner would rather do by hand.

## Decisions

A few points in the ticket's own "how we'll try to break it" list are genuine design choices, not implementation details — they go to the owner rather than being guessed:

```markdown
<!-- marvin:decisions -->
### cycle: PR-to-PR mutual wait ("a PR that itself waits on this ticket's PR") — in scope for #1682, or deferred?
- [ ] A: Deferred. At pickup time a ready ticket is only checked against open PRs and running builds, never against another not-yet-started ready ticket, so two ready tickets structurally cannot hold each other (only the one dispatched first becomes a "running build" that can then hold the other). A true PR-depends-on-PR cycle only becomes possible once the PRD's later **stacking** ticket lets a build start on top of another PR — that ticket should carry the cycle check and test. #1682 adds a test proving the structural guarantee instead.
- [ ] B: Add an explicit cycle guard now (detect A waits-on-B waits-on-A among open PRs' recorded "waits for" state) even though nothing in #1682's scope can trigger it yet, so the check exists before stacking lands.

### running-build-footprint: a running build with no pushed branch yet (no commits visible to git)
- [ ] A: Fall back to that ticket's own predicted `## Files` section (same source `ticket_footprint` already uses before any build starts). Cheapest, but can hold on a prediction that turns out wrong once the build's real diff appears.
- [ ] B: Treat it as unknown (not held, flagged) until it has pushed a `pipeline/<repo>#<n>` branch MARVIN can diff. Never holds on a guess, but a ticket starting the same minute as a sibling on the same files briefly isn't caught until the sibling's first push.
```

## Tests (written first)

All in `lib/tests/test_pickup_overlap.py` (new, mirrors `lib/tests/test_footprint.py`'s style) and additions to `lib/tests/test_ticket_pipeline.py`, `dashboard/test/board.test.js`, `dashboard/test/boards.test.js`, plus a `next_step` test file (there is none yet; add `dashboard/test/next_step.test.js`, since `ticketStep` currently has no dedicated test file — covered only indirectly today in `workshop_now.test.jsx`).

From "How we'll try to break it":
1. Two Macs scanning at once pick two tickets that overlap each other — only one starts: test that two never-started `ready-for-agent` tickets whose footprints overlap are **both** returned ready (neither holds the other); only a `claimed:`/running one can hold a sibling. (Concurrency itself stays the existing `_scan_lock`'s job — no new test needed there.)
2. The PR it waits for merges between the check and the start: a hold is never cached — a second `holds()` call fed a `facts["prs"]` list with that PR removed returns no hold for the same ticket.
3. A held ticket's blocking PR is force-pushed to touch different files: a second `holds()` call fed updated `files` with no shared path returns no hold.
4. A `main-red`-labelled ticket overlapping every open PR is never held.
5. An `owner-decisions`-labelled ticket overlapping every open PR is never held.
6. The PR cache is stale/missing (`ticket_evidence.gather` returns `None`, or raises): `holds()` returns no holds and a reason string a caller can log/print; `_unclaimed_ready_tickets` dispatches as if the check didn't run, with a logged line saying why (mirrors `test_unclaimed_ready_still_dispatches_when_evidence_unreadable`).

Misuse the section didn't name:
7. Empty/prose-only `## Files` section → `unknown=True` → not held, but flagged (not silently dropped).
8. `## Files` section is `*`/"everything" → treated as unknown, same as 7, never holds every other ticket.
9. An open PR with hundreds of changed files doesn't hang or blow up the comparison (bounded by `overlap()`'s existing set/glob loop — a timing-bounded smoke test, not a hard limit).
10. A PR's `files` field missing/null (gh gave a malformed record) → `pr_footprint` falls back to `unknown=True` for that PR only → a ticket is never held against an unknown PR footprint (no guessing).
11. A ticket's own open PR (review-findings draft, or a sent-back ticket's reopened PR) never holds the ticket against itself — exclude any PR whose `headRefName` equals `_branch_for(f"{repo}#{n}")` from the pool checked against ticket `n`.
12. Repeats: calling `holds()` twice with identical inputs is idempotent (no shared mutable state, same result).
13. Stale claim: a ticket carrying a `claimed:*` label with no live `run_ticket` process (board.js's `STALE_CLAIM_MS` case) must not hold other tickets via its predicted footprint — "running build" means a live process (from `running_tickets.current()`/`task_dispatch`), not a label alone.
14. `clone` unreadable or git calls fail (permissions, missing checkout): running-build footprint lookup degrades to "unknown" (flagged) rather than raising and killing the scan.

Dashboard side:
15. `deriveColumnCore` given `overlapByNumber[n] = {heldBy: {kind:'pr', number: 42}}` on an otherwise `ready-for-agent` issue → `column: 'blocked'`, `reason: 'Waits for PR #42 (same files)'`, card carries `waitsFor: {kind:'pr', number:42}`.
16. `deriveColumnCore` given `overlapByNumber[n] = {flag: 'files unknown'}` on an otherwise `ready` issue → column/owner unchanged, reason gets `(files unknown)` appended (same additive-note pattern as the existing "on hold, not blocking" notes in `deriveColumn`).
17. `ticketStep` given `{column: 'blocked', reason: 'Waits for PR #42 (same files)'}` → `{owner: 'nobody', verb: 'Waits for PR #42 (same files)', section: 'waiting'}` (new regex branch before the generic `openBlockers` fallback, which would otherwise say the generic "Blocked" and lose the reason).
18. `getOverlap` (new, mirrors `getEvidence`): CLI failure resolves to `{}`, never throws into `loadBoard`; result is cached for the same TTL window.
19. `boardInputs` in `index.js` fetches overlap alongside evidence/board data/other-projects' PRs in the same `Promise.all` — a wiring test confirming `loadBoard` receives `overlapByNumber`.

## Task List

1. `lib/ticket_evidence.py`: add `files` to the open-PR `gh pr list --json` field list in `gather()` (same call; `merged` list unaffected, it isn't used for overlap).
2. `lib/ticket_pipeline.py`: factor the clone-resolution lines out of `_evidence_facts` (635-640) into `_clone_for(repo)`, called by both `_evidence_facts` and the new overlap step.
3. New `lib/pickup_overlap.py`: `holds(ready, issues, facts, repo, clone, rules)` — per ready ticket not labelled `main-red`/`owner-decisions`: build its footprint (`footprint.ticket_footprint`); if unknown, flag; else compare against every open PR's footprint (`footprint.pr_footprint`, excluding the ticket's own branch via `_branch_for`) and every **live** claimed ticket's footprint (git diff on its pushed `pipeline/<repo>#<n>` branch via `footprint.git_footprint` when present in `facts["branches"]`, per the Decision above); on the first/lowest-numbered overlap, record `{"heldBy": {"kind", "number", "files"}}`. Include a `report(repo)` CLI entry point shaped like `ticket_evidence.py report <repo>` for the dashboard side. Handle `facts is None` → `{}` plus a logged reason.
4. `lib/ticket_pipeline.py:_unclaimed_ready_tickets`: after the review-findings drop (~line 279), call `pickup_overlap.holds(...)`; drop held tickets with a logged `hold ... waits for ...` line (same shape as the existing `skip ... work already exists` line); log but keep flagged tickets.
5. Write `lib/tests/test_pickup_overlap.py` (tests 1-14) and the `_unclaimed_ready_tickets` additions in `lib/tests/test_ticket_pipeline.py` (test 6, 13).
6. New `dashboard/electron/main/board.js`: thread `overlapByNumber = {}` through `buildBoard`'s options into `deriveColumnCore` (new `heldBy` branch before the `ready-for-agent` fallback) and `deriveColumn`'s notes wrapper (the `flag` note); add `waitsFor` to the assembled card.
7. `dashboard/src/lib/next_step.js:ticketStep`: add the `/^Waits for /` branch in the `t.column === 'blocked'` section.
8. `dashboard/electron/main/boards.js`: add `getOverlap`/`clearOverlapCache`, mirroring `getEvidence`'s CLI-cache pattern, pointed at `pickup_overlap.py report`.
9. `dashboard/electron/main/index.js:boardInputs`: add `getOverlap(repo)` to the existing `Promise.all`, pass `overlap` into `loadBoard`; `boards.js:loadBoard` threads it into both `buildBoard({ overlapByNumber })` calls.
10. Write/extend `dashboard/test/board.test.js`, `dashboard/test/boards.test.js` (tests 15, 16, 18), and new `dashboard/test/next_step.test.js` (test 17), plus a wiring check for 19.
11. `CONTEXT.md`: document the pickup hold under "ticket pipeline" (what holds, what never holds, how it clears), per the ticket's own Docs note.