I now have the complete picture. Here's the implementation plan.

## North-star fit

**Reuses before adding anything new:**
- `assertChecksGreen`'s rollup-polling shape (`ci_status.js:75-92`) for the new post-push wait — same `gh pr view --json ...` + `MergeFailure(refusal(...))` pattern, not a new mechanism.
- `checkRuns`'s dedup-by-recency (`newer()`, `ci_status.js:52-58`) — exported and reused rather than reimplemented, which is exactly the fix for must-fix finding #2 (the parked attempt built its own naive "last wins" map instead of reusing this).
- `gateCheckNames`/`requiredCheckNames`'s JSON-reading shape (`ci_status.js:97-116`) for a new sibling, `ciOnlyCheckNames`.
- The existing CI_FAILED→reengage call site (`merge.js:907-919`) is copied verbatim for the new call site, including the `ticketNumber === null` guard (must-fix finding #4) and the "rethrow anything that isn't this MergeFailure" guard (must-fix finding #5).
- CONTEXT.md's already-documented rule for the auto-send-back scan — "Cancelled / timed-out / still-running checks never trigger a rebuild (the runner's fault, not the code's)" (CONTEXT.md:1674) — reused as the classification rule for this wait too, rather than inventing a new one.
- `sleep`/`noSleep` dependency-injection pattern already used throughout `merge.test.js` (e.g. line 1199) for deterministic tests of the new poll loop.

**Why this is the simplest sufficient approach:** GitHub's native `gh pr merge --auto` would still need our own polling to observe/report an outcome (CI_FAILED comment, reengage, timeout), so it buys nothing and would lose the existing structured-failure machinery. A bespoke per-check-name "shadow status" scheme (what the parked attempt tried, per the must-fix findings) duplicates `ciState`'s dedup logic badly. Polling the same rollup `assertChecksGreen` already polls, with the same failure shapes, is the smallest correct addition.

**Where it spends/saves:** per **marvin#1101** ("No required check makes the queue wait on GitHub" — explicit AC, confirmed in `ci_status.test.js:119-122`), marvin's own `.github/required-checks.json` has zero `where: "ci"` entries today, so for marvin's own merges this wait is a verified no-op (0 extra GitHub calls, 0 extra latency) — it only spends time/GitHub-budget on projects that declare a check only GitHub can run, which is exactly the case nothing else covers. This preserves #1099/#1101's reliability win while still satisfying what #826's branch protection will mechanically require.

**Capability:** pure pipeline-reliability work (north star 2's precondition: nothing breaks silently); no user-facing capability change.

**A ticket-vs-code correction:** the ticket's "What to build" says wait on "the names in `.github/required-checks.json`" (= all of them), but Gil's own later scope-note narrows this using #1099/#1101. Taking the scope-note as authoritative (it's the owner's explicit narrowing, and the literal text would make #1099/#1101's whole point to reintroduce the exact GitHub-runner-flakiness latency those tickets just removed), I resolve the wait set as **only the `where: "ci"` required checks** (`requiredCheckNames` minus `gateCheckNames`), not the full list. This is stated here rather than guessed silently.

**A second resolved ambiguity:** CANCELLED/TIMED_OUT on a required check map to **pending** (subject to the timeout), not CI_FAILED — per CONTEXT.md's documented "runner's fault" rule and because must-fix finding #2's second bullet explicitly says a fresh CANCELLED "sent the PR back wrongly." Only FAILURE/ERROR/ACTION_REQUIRED/STARTUP_FAILURE produce CI_FAILED.

## Tests first

**`ci_status.js` — `requiredCheckState(rollup, names)` (new, pure):**
1. All required names passing (incl. SKIPPED/NEUTRAL) → `passing`.
2. A name reporting only CANCELLED or TIMED_OUT → `pending`, not `failing`.
3. A name reporting FAILURE/ERROR/ACTION_REQUIRED/STARTUP_FAILURE → `failing`, named.
4. A name absent from the rollup entirely (never reported) → `pending`.
5. Stale CANCELLED + fresh FAILURE (same name, reruns) → `failing` (fresh wins) — must-fix finding #2, bullet 1.
6. Stale FAILURE + fresh CANCELLED (same name) → `pending`, not `failing` — must-fix finding #2, bullet 2.
7. A commit-status entry and a check-run entry sharing one name (different `checkRuns` keys) → deduped by name, not double-counted — ticket's own "Commit statuses and check runs with the same name" case.
8. A failing/pending name not in `names` is ignored.
9. Empty `names` → `passing` immediately.
10. `rollup` null/`[]` with non-empty `names` → every name `pending`, no crash — malformed input.

**`ci_status.js` — `waitForRequiredChecks(prUrl, exec, opts)` (new, async):**
11. Passes on the first poll once `headRefOid === sha`.
12. Pre-push race: polls report the old `preSha` first → keeps polling (no throw), succeeds once `headRefOid` becomes `sha` and checks pass — fixes must-fix finding #1.
13. A genuinely different third `headRefOid` → throws `HEAD_MOVED` promptly, naming the sha, never loops the full timeout.
14. A failing required check once head matches → throws `CI_FAILED` naming it, promptly.
15. CANCELLED/TIMED_OUT that never clears → `CI_TIMEOUT` after the stated limit, naming it, not `CI_FAILED`.
16. A name that never appears at all → same `CI_TIMEOUT` path.
17. `gh pr view` throwing or returning unparsable JSON on some polls → tolerated, counts toward the budget, still succeeds if a later poll is healthy, still times out if GitHub stays broken the whole window — "errors or rate limits while the gate waits."
18. Still-queued-then-passes across several polls succeeds — "checks that are still queued."
19. Empty `names` (today's marvin config) → resolves with **zero** `gh pr view` calls — regression guard for #1099/#1101.
20. A continuous stream of poll errors never exceeds the stated timeout by more than one poll interval — "never hangs the merge queue" (AC3) under sustained failure, not just success.

**`merge.js` — capturing `sha`/`preSha`:**
21. `rebaseAndRetest`'s successful result includes `sha` = `git rev-parse HEAD` in the scratch clone, taken right before the push.
22. The "merge main instead" path (#1183) captures the merged-in commit's `sha` too.
23. If capturing the sha itself errors, the gate still returns `{ ok: true }` without `sha` rather than failing a good retest.
24. `defaultShouldGateMerge` returns `headRefOid` from the same `gh pr view` call it already makes (no extra GitHub request), for both `gate: true` and `gate: false`.

**`merge.js`/`mergePr` — end-to-end (new describe block, mirroring `merge.test.js:1090`'s existing CI harness):**
25. A CI-only check passing on the rebased commit: waits, then merges; `gh pr merge` is only called after the passing poll (ordering).
26. A CI-only check failing: reengages as `CI_FAILED` naming it, `gh pr merge` never called — same shape as the existing pre-rebase CI_FAILED test.
27. A CI-only check that never reports: refuses as `CI_TIMEOUT`, **not** reengaged/sent back, `gh pr merge` never called.
28. Marvin's own repo (no `where: "ci"` entries) merges exactly as before with zero extra `gh pr view` calls — regression guard for #1099/#1101's promise.
29. `ticketNumber === null` hitting `CI_FAILED` from this wait doesn't crash `recordFailureFn`/`reengage` — must-fix finding #4.
30. A non-`MergeFailure` error from the wait propagates unchanged, isn't swallowed — must-fix finding #5.
31. Stage history records a `gate:failed` entry for a post-rebase `CI_FAILED`/`CI_TIMEOUT`/`HEAD_MOVED`, distinct from the `gate:passed` already recorded for the local retest.

**`merge_order.js`:**
32. `HOLD_UNTIL.CI_TIMEOUT === 'later'` (bounded backoff before the queue retries, like `GATE_INFRA`), checked via the existing `HOLD_UNTIL`/`holdKey` test pattern.

## Decisions

<!-- marvin:decisions -->
### wait-timeout: How long should the gate wait for GitHub's own check before giving up as CI_TIMEOUT?
- [ ] A: 70 min (observed max run time of 65 min, per #1099, plus margin)
- [ ] B: 90 min (generous buffer for a queued, not just a running, check)
- [ ] C: 45 min (fail fast; a timed-out PR just gets re-approved sooner)

## Task List

1. `ci_status.js`: export `newer()` (currently unexported); add `requiredCheckState(rollup, names)` built on `checkRuns`+`newer()`, classifying CANCELLED/TIMED_OUT as pending rather than failing.
2. `ci_status.js`: add `ciOnlyCheckNames(dir)` sibling to `gateCheckNames`/`requiredCheckNames` (filters `where === 'ci'`).
3. `ci_status.js`: add `waitForRequiredChecks(prUrl, exec, { sha, preSha, names, timeoutMs, pollMs, sleep, now })` using `requiredCheckState`, the HEAD_MOVED tolerance (poll while head is `sha` or `preSha`), and error-tolerant polling.
4. `merge.js`: capture `sha` (`git rev-parse HEAD` in the scratch clone before push) in `rebaseAndRetest`'s success return, on both the rebase and the merge-main-instead paths.
5. `merge.js`: extend `defaultShouldGateMerge`'s existing `gh pr view --json headRefName,body` call to also fetch `headRefOid`, and return it (`preSha` for the caller).
6. `merge.js`: import `ciOnlyCheckNames, waitForRequiredChecks` from `./ci_status.js`; in `mergePrUnqueued`, inside the `if (gate)` block, after `postGateStatus` and before the `merging` stage starts, call `waitForRequiredChecks` when `ciOnlyCheckNames(...)` is non-empty, with the same CI_FAILED→reengage handling as the existing pre-rebase call, and a `stage('gate', 'failed', ...)` + rethrow for `CI_TIMEOUT`/`HEAD_MOVED`.
7. `merge.js`: thread `waitForRequiredChecksFn` through `mergePrUnqueued`'s `deps` for test injection, consistent with `rebaseAndRetestFn`, `uiEvidence`, `decisions`, etc.
8. `merge_order.js`: add `CI_TIMEOUT: 'later'` to `HOLD_UNTIL`.
9. Write/extend the tests above in `dashboard/test/ci_status.test.js` and `dashboard/test/merge.test.js` (and `merge_order.test.js` for item 8) before each corresponding implementation step (TDD).
10. Run the full Python + dashboard suites (not just affected tests) before opening the PR, given `merge.js`/`ci_status.js` are merge-gate-critical shared infrastructure.