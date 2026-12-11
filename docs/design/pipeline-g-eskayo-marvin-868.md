## North-star fit

**Reuses:** `requiredCheckNames()` (already built for #1094, `ci_status.js:109-116`) for the exact name list to wait on; `checkRuns()`'s existing newest-run dedup (`ci_status.js:52-69`) instead of re-rolling a name→conclusion map (the previous attempt's parked bug: a fresh-vs-stale rerun disagreement); the `refusal()`/`MergeFailure` shape and the existing non-reengage pattern already used for `GATE_INFRA`/`MERGE_REFUSED`/`MERGE_TIMEOUT`-style machine failures (`merge.js:964-991`); `mergeableNow`'s poll-with-tolerant-errors shape (`merge.js:800-813`) as the model for polling `gh pr view`; the existing `sleep` DI point already threaded through `mergePrUnqueued`'s `deps`. No new file, no new dependency.

**Simplest sufficient approach:** one new function in `ci_status.js` (`waitForRequiredChecks`) plus two small call-site changes in `merge.js` — capture the pre-push and post-push sha in `rebaseAndRetest`'s return, and call the wait once, after a successful gate result and before `gh pr merge`. No new config, no new file; `.github/required-checks.json` and `requiredCheckNames()` already say which checks to wait for.

**Resources:** adds one bounded `gh pr view` poll loop (≤70 min wall clock, ~20 s interval ⇒ ~210 calls worst case) only on the already-rare path where a gate rebase actually ran; every other merge is unaffected. No extra machine load (it only reads GitHub, never runs tests again).

**Phone-OS fit:** closes a reliability gap (#826's branch protection currently can't be turned on because of this), which is the stated precondition of north star 2.

**Capability:** this is pure infrastructure reliability — it removes a failure mode, it doesn't change what a human does, so "more capable vs. more passive" doesn't apply here.

## What I verified against the code (not just the ticket text)

- `.github/required-checks.json` currently has **no `where: "ci"` entries** — all four checks (`Rules`, `Python tests`, `Dashboard unit tests`, `Secret and transcript scan`) are `where: "both"`, so today `gateCheckNames()` and `requiredCheckNames()` return the *same* four names. The ticket's "not the gate's own checks" distinction is about not depending on the gate's own best-effort `MARVIN gate` status post (`postGateStatus`) — the fix must wait on the *named* checks GitHub's CI actually runs (`requiredCheckNames()`), generically, not hardcode today's overlap.
- A push to a PR branch does **not** match `ci.yml`'s `on: push: branches: [main]`; it retriggers via `on: pull_request` (synchronize), which GitHub fires for a force-push too. So after the gate's push, GitHub genuinely reruns all four jobs fresh on the new commit — this is a real wait, not a formality.
- `ciState()` (used pre-gate by `assertChecksGreen`) has **no** per-name dedup across reruns — only `checkRuns()` does, via `newer()`. The parked must-fix finding about stale-vs-fresh rollup entries is exactly this gap; building the new wait on `checkRuns()` from the start avoids reintroducing it, rather than patching `ciState()` (which other callers already depend on unchanged).
- `rebaseAndRetest`'s current return (`{ ok: true, flaky?, merged? }`) carries no commit sha at all — the wait needs both the pushed sha and the pre-push sha (for the head-move race), so that return has to grow two fields.

## Decisions

None needed. The two implementation calls that could have gone either way both follow a pattern already established in this file, so I made the call rather than raising it:
- **`CI_TIMEOUT` and `HEAD_MOVED` do not reengage** (no rework sent back) — same treatment as the existing `GATE_INFRA`/`MERGE_REFUSED` codes: the PR's code isn't known to be at fault, so it's refused with "approve again," not sent back.
- **Timeout = 70 minutes**, chosen to sit above the slowest single required job's own CI timeout (`python-tests`: 60 min in `ci.yml`), so a check that is genuinely still running is never mistaken for one that "never reports."

## Tests to write FIRST

In `dashboard/test/ci_status.test.js` (new `describe('waitForRequiredChecks (marvin#868)', ...)`), mirroring the file's existing `vi.fn()` / fake-rollup style:

1. **All required checks pass** → resolves (no throw), using a rollup where every required name is `COMPLETED`/`SUCCESS`.
2. **A required check fails** → rejects `MergeFailure` with `{ code: 'CI_FAILED', action: 'reengage', message: expect.stringContaining(<name>) }`, naming it.
3. **Still queued/running** → one poll shows `IN_PROGRESS`, the next shows `SUCCESS`; resolves after exactly 2 polls (inject a fake `sleep` that resolves immediately and asserts call count), proving it waits rather than failing or returning early.
4. **Pre-push race (parked must-fix #1):** first poll's `headRefOid` is `preSha` (not yet the pushed `sha`); a later poll reports `sha` with all checks green → resolves, never throws `HEAD_MOVED`.
5. **Head moved to a third commit** (`headRefOid` is neither `sha` nor `preSha`, e.g. someone else pushed) → rejects `{ code: 'HEAD_MOVED', action: 'escalate' }` naming the unexpected sha, and does **not** keep polling past that.
6. **Stale CANCELLED beside fresh FAILURE, and the reverse (parked must-fix #2):** two rollup entries for the same check name/workflow with different `startedAt`, older `CANCELLED`/newer `FAILURE` and also older `FAILURE`/newer `CANCELLED` (array order deliberately reversed from time order in one case) → the *newer* entry decides in both directions (`CI_FAILED` naming it when the newer one failed; still-pending treatment when the newer one is a fresh in-progress rerun), proving it rides on `checkRuns()`'s dedup, not array order.
7. **A required name that never appears in the rollup at all** (never triggered) past the deadline → rejects `{ code: 'CI_TIMEOUT' }` naming it, using injected `now`/`sleep` so the test runs in milliseconds, not minutes.
8. **GitHub errors / rate limits while waiting:** `exec` rejects on several polls, then succeeds with a green rollup → resolves (errors tolerated, not fail-fast); and a persistently-rejecting `exec` past the deadline → rejects `CI_TIMEOUT` (never hangs forever — bounded by the same injected clock as test 7).
9. **Checks that are still queued** (status `QUEUED`, no `startedAt`) → same as 3, treated as not-done, not failing.
10. **Empty/undefined required names list** → resolves immediately without ever calling `exec` (no checks required means no wait; also covers "misuse": malformed `required-checks.json` already yields `[]` from `requiredCheckNames()` upstream).
11. **Malformed rollup entries** (`null`, non-object elements mixed in) → resolves/behaves per `checkRuns()`'s existing guard, never throws `TypeError`.

In `dashboard/test/merge.test.js`:

12. **`rebaseAndRetest` returns `sha` and `preSha`** on a successful push (extend the existing `describe('rebaseAndRetest', ...)` real-git test at `merge.test.js:565`): `result.preSha` equals the feature branch's remote sha *before* the call, `result.sha` equals its remote sha *after* (both via the test's existing `currentRemoteSha` helper plus a local-worktree `git rev-parse HEAD` check), and they differ.
13. **End-to-end: a gated merge with a rebase waits, then merges** — extend `describe('merging waits for the repo's own CI', ...)` (`merge.test.js:1090`) with `gate: true` and a `rebaseAndRetestFn` mock returning `{ ok: true, sha: 'b'.repeat(40), preSha: 'a'.repeat(40) }`; `exec` answers `gh pr view ... headRefOid,statusCheckRollup` with the pushed sha and a green rollup → `gh pr merge` is eventually called and `result.merged` is `true`.
14. **A required check fails on the rebased commit** → same setup with a `FAILURE` rollup entry → `result` is `{ merged: false, reengaged: true, code: 'CI_FAILED' }`, `reengage` called with a comment naming the check, and `gh pr merge` is **never** called (assert `exec` was not called with `['pr', 'merge', ...]`, matching the existing assertion style at line 1104/1129).
15. **A check never reports (timeout)** → rollup never includes the required name; with an injected fast clock, `mergePr` rejects `{ payload: { code: 'CI_TIMEOUT', action: 'escalate' } }`, `reengage` is **not** called (misuse case: distinguishes "machine/CI problem" from "code problem" per the GATE_INFRA convention), and the per-repo queue (`inRepoQueue`) still resolves/moves on — assert a second queued `mergePr` call for a different PR in the same repo completes without waiting on the first's full timeout (covers "never hangs the merge queue").
16. **`ticketNumber === null`** (a hand-authored PR with no linked ticket) combined with a `CI_FAILED` wait result → `mergePr` still rejects/returns the refusal without throwing on the `reengage` call (mirrors the existing null-ticket guard pattern at `merge.js:895`, `:911`), proving `stage()`/`recordFailureFn` don't crash on a null ticket.
17. **An error that is not a `MergeFailure`** bubbling out of `waitForRequiredChecks` (e.g. a thrown plain `Error` from a broken mock) propagates unchanged out of `mergePrUnqueued` rather than being swallowed (mirrors the existing `throw e` fallback at `merge.js:918`).
18. **`!gate` (no rebase happened)** → `waitForRequiredChecks` is never called at all (assert `exec` is never called with `headRefOid` args), confirming the wait is scoped to only the rebase path, leaving the existing non-rebase CI behavior (tested at `merge.test.js:1090-1145`) untouched.

## Task List

1. **`ci_status.js`:** add `CI_CHECKS_TIMEOUT_MS` (70 min) export and `waitForRequiredChecks(prUrl, exec, names, { sha, preSha, sleep, timeoutMs, pollMs, now })`, built on `checkRuns()` for per-name dedup; throws `MergeFailure` with codes `CI_FAILED` (action `reengage`), `CI_TIMEOUT`, or `HEAD_MOVED` (both action `escalate`); returns immediately when `names` is empty.
2. **`merge.js` — `rebaseAndRetest`:** capture `preSha` (origin head, right after the scratch worktree is created, before rebase/merge) and `sha` (scratch `HEAD`, right before the push); add both to the `{ ok: true, ... }` return.
3. **`merge.js` — `mergePrUnqueued`:** after a successful gate result (`result.ok`, inside the `if (gate)` block, after the flaky/stage-passed handling and before `postGateStatus`), call `waitForRequiredChecks(prUrl, exec, requiredCheckNames(ctx ? ctx.clone : REPO_PATH), { sha: result.sha, preSha: result.preSha, sleep })`; on `CI_FAILED` with a known `ticketNumber`, record the stage/failure and `reengage` (mirroring the existing pre-gate `CI_FAILED` block at lines 907-919) and return the same `{ merged: false, reengaged: true, ... }` shape; on `CI_TIMEOUT`/`HEAD_MOVED`, record the stage/failure and rethrow (no reengage); any other error rethrows unchanged.
4. **Tests 1-11** in `dashboard/test/ci_status.test.js` for `waitForRequiredChecks` in isolation.
5. **Tests 12-18** in `dashboard/test/merge.test.js` for the `rebaseAndRetest` sha/preSha fields and the end-to-end `mergePrUnqueued` wait/merge/refuse/timeout paths.
6. Run `venv/bin/python lib/required_checks.py drift` and the full dashboard suite to confirm nothing about `.github/required-checks.json`'s shape needs to change (it shouldn't — this ticket only consumes the existing list).