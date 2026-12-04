## North-star fit

**Reuses:** the entire merge-queue/conflict-detection stack already built for #231/#225/#314/#1097/#1183/#1094 — `merge_order.js` (`enrichForOrder`, `ownReason`, `mergeOrder`), `rebase_status.js`'s `pr-rebase-status.json` (post-merge `git merge-tree` check, already carries conflicting `files`), `merge_queue.js`'s `markConflict`/`conflictHead`/`conflictTold`/`CONFLICT_TELL_MS` (already dedupes the stuck-notice once per day per commit), and index.js's `onWaiting` → `triggeredResolver` Map (already triggers `triggerTicketPipeline()` once per head commit, on a trigger not a timer — this already satisfies acceptance-criterion bullet 2). Comment-posting reuses the existing `gh pr comment ... .catch(() => {})` pattern (`merge.js:1009`, `deny.js:64`). No new store, no new polling loop, no new file format.

**Why simplest sufficient:** the actual defect is narrow — `dashboard/src/lib/prState.js`'s `mq?.queued` branch (describeState, prState.js:95-97) fires *before* the PR's own blockers (`pr.conflicts`, failing checks, Decisions, needsImages), so an approved-and-queued PR that conflicts (or has any other own-blocker) always renders the generic "Approved: in the merge queue" headline, masking the real reason — exactly the bug reported and exactly must-fix finding #2 from the parked attempt. The fix is a reorder of existing checks, not new state. The only genuinely new behavior is: (a) wording ("Held: conflicts with main"), (b) propagating `files` that `enrichForOrder` already drops on the floor, and (c) making the already-built once-a-day stuck notice also post a PR comment.

**Deliberately avoiding the prior attempt's mistake:** that attempt changed `conflict-repair.json`'s shape from `{key: sha}` to `{key: {sha, files}}` and broke `mr_review.js:queueLines`. This plan does **not** touch that file's shape — `repairFailed` stays a flat sha map (it only decides "needs a rebuild" vs "MARVIN is fixing it" text). Conflicting files come from the already-separate `pr-rebase-status.json` (`rb.files`), which `enrichForOrder` reads but currently discards.

**Token/resource cost:** near-zero new compute — a few extra fields threaded through an object that's already built every evaluation, one extra `gh pr comment` call that already happens at most once per PR per day (bounded by `CONFLICT_TELL_MS`).

**User capability:** the owner stops being silently misled by a card that says "in the merge queue" for a PR that will never move; he sees why, and sees it wherever he looks (dashboard + PR thread), per north star 3 (raises a person's situational awareness rather than automating the decision away from him — he still decides when a real conflict needs his hand).

**Machine:** no machine-placement question — this is pure webhook/dashboard logic, runs wherever the webhook server already runs (the merge Mac).

## Decisions

<!-- marvin:decisions -->
### stale_review: "If the rebase needs the owner's re-approval (stale review), the card says that, not 'queued'" — build this, or mark N/A?
- [ ] A: Mark N/A for now. MARVIN's merge queue is its own approval record (`merge-queue.json`), independent of GitHub's native PR review feature; the gate requires required status checks + Decisions-answered + the dashboard's Approve, never a GitHub "Approved" review. No code path today dismisses or checks a GitHub review on a force-push rebase, so "stale review" can't currently occur. Revisit only if a repo's branch protection starts requiring GitHub review approval.
- [ ] B: Build it anyway: after `conflict_repair.py` force-with-leases a rebase, read the PR's `reviewDecision` via `gh pr view --json reviewDecision`; if it comes back `REVIEW_REQUIRED` or `CHANGES_REQUESTED` where it wasn't before, show a new card state ("Needs your review again") instead of "queued".

## Tests to write first

From "How we'll try to break it":

1. **Conflicting at approval time** (`pr.conflicts: true`, no `mergeQueue`) still shows `kind: 'conflict'`, headline `Held: conflicts with main` — `dashboard/test/pr_state.test.js`.
2. **Conflicting after approval, while queued**: `mergeQueue: { queued: true, state: 'waiting', reason: 'Held: conflicts with main · MARVIN is fixing it', conflict: true }`, `conflicts: false` (GitHub's `mergeable` still stale/UNKNOWN) → must still render `kind: 'conflict'` / `Held: conflicts with main`, **not** `in-queue` — this is the regression test for the exact bug reported (currently `mq?.queued` wins and masks it). `dashboard/test/pr_state.test.js`.
3. **Priority ordering regression guard**: a queued PR with failing checks (`mergeQueue.queued: true`, `checks.state: 'failing'`) must show `checks-failed`, not `in-queue`; a queued PR with pending Decisions must show `decisions-pending`, not `in-queue`. (Generalizes must-fix finding #2 beyond just conflicts, since the same masking bug applies to every own-blocker, not only conflict.) `dashboard/test/pr_state.test.js`.
4. **Non-regression**: the legitimate "stacked wait" case (`mergeQueue: { queued: true, state: 'waiting', reason: "waits for #936 (it's built on it)" }`) still shows `in-queue` / "Approved: in the merge queue" (existing test, must stay green — proves the fix is a targeted reorder, not the broken `state !== 'waiting'` narrowing the prior attempt tried).
5. **Files in the reason text, both routes**: `merge_order.js`'s `ownReason` — a conflict with `rebaseStatus[...].files` set produces `Held: conflicts with main after #970 in a.js, b.js · MARVIN is fixing it`; a conflict with no known files omits the `in ...` clause cleanly (today's 4 existing exact-string assertions in `merge_order.test.js:195,197,200,210` get the `Held: ` prefix added, plus one new case with files).
6. **repairFailed still decides "needs a rebuild" vs "MARVIN is fixing it"**, unaffected by the files addition (existing behavior, re-asserted with the new prefix).
7. **A real conflict on a hand-made (non-`pipeline/`) PR** still reaches the "flagged once per commit, never sent for an agent rebuild" path — no regression (existing `conflict_repair.py` test, re-run unchanged, not modified).

Misuse the ticket's list didn't name, that I'm adding:

8. **Huge file list**: a conflict touching 50 files truncates sensibly in the card detail (reuse the `needsImages` truncation pattern — first 3 + "and N more") instead of printing an unbounded string.
9. **Empty/malformed `files`**: `rb.files` undefined, `null`, or not an array → treated as `[]`, no crash.
10. **Dependency failing**: the new `gh pr comment` call in `onStuck` throws (PR closed, network down, token revoked) — must not stop the queue or the notify() call (`.catch(() => {})`, mirroring `merge.js:1009`).
11. **Repeats / once-per-commit**: the stuck notice (and now its PR comment) fires exactly once per conflicting head commit per day — re-assert the existing `merge_queue.test.js:519` "tells once... never before, and again only for a new conflicting commit" test still passes, and extend it (or the pure comment-text builder) to assert the comment body is built from the same single source as the notify() message (no duplicated/diverging wording).
12. **Stale state**: once a new commit replaces the conflicting head (resolver's push), the hold clears and the queued PR keeps its original `approvedAt`-based place in line (existing `merge_queue.test.js:169` test, re-verified unchanged since `markConflict`/`heldOn` logic isn't touched).
13. **Wrong order / concurrency**: two Macs' webhooks both evaluate the same queued conflicting PR around the same time — `conflictTold` write is idempotent per commit (existing store-level test, unchanged).
14. **A person's mistake**: Deny on a held-conflicting PR drops it from the queue same as any other PR (existing generic `remove()` path, no new behavior, sanity-checked by inspection, not a new test).

## Task List

1. `dashboard/webhook-server/merge_order.js`: in `enrichForOrder`, propagate `conflictFiles: rbConflict ? (rb.files || []) : []` onto the enriched PR (alongside `conflict`/`conflictAfter`); in `ownReason`'s conflict branch, build the reason as `` `Held: conflicts with ${base}${after}${files} · ${pr.repairFailed ? 'needs a rebuild' : 'MARVIN is fixing it'}` `` with a truncated `files` clause (first 3 + "and N more", empty when none).
2. `dashboard/src/lib/prState.js`: reorder `describeState` so the PR's own blockers — `pr.conflicts` (widened to `pr.conflicts || pr.mergeQueue?.conflict`), `ci.state === 'failing'`, `pr.needsImages`, `pr.vague`/Decisions — are checked *before* `mq?.state === 'running'` / `mq?.queued`; rename the conflict headline to `` `Held: conflicts with ${main}` `` and reuse `pr.mergeQueue`'s/`rb`'s file list (with truncation) in the detail text. Update `SAID_BY_HEADLINE.conflict` to `/^Held: conflicts with\b/`.
3. `dashboard/webhook-server/merge_queue.js`: add a small pure exported helper (e.g. `conflictStuckComment(days)`) building the markdown comment body, reusing the exact wording already used for `notify()` in `index.js`'s `onStuck`, so there's one source of truth for both destinations.
4. `dashboard/webhook-server/index.js`: in the `onStuck` callback, after the existing `notify.notify(...)` call, also `execAsync('gh', ['pr', 'comment', pr.url, '--body', conflictStuckComment(days)]).catch(() => {})`.
5. Decision #stale_review resolved by the owner before/while this ships (see Decisions section); if B, add the `reviewDecision` read to the resolver's post-push step and a new `prState.js` card state — otherwise no further code.
6. Update the 4 existing exact-string assertions in `dashboard/test/merge_order.test.js` for the new `Held: ` prefix; add the new files-present case (test #5).
7. Write/extend `dashboard/test/pr_state.test.js` for tests #1–#4, #8–#9 above.
8. Extend `dashboard/test/merge_queue.test.js`'s "#1183" describe block to cover the new comment-building reuse (test #11).
9. Run the full JS test suite (`dashboard`) plus the Python conflict-repair suite (`lib/tests/test_conflict_repair.py`) to confirm no regression, per the full-suite-before-merge rule.