## North-star fit

**Reuses:** `requiredCheckNames()` (`dashboard/webhook-server/ci_status.js:109`, marvin#1094 — "every check name branch protection requires on main") for the name list to wait on; `checkRuns()` (`ci_status.js:60`, already deduping reruns via `newer()`) as the basis for a new `requiredChecksState()` helper, instead of re-deriving dedup logic a second time, which is exactly what tripped up two of the three parked attempts (comment finding #2: a hand-rolled "matched" map disagreed with `newer()`'s time-based pick on stale-vs-fresh reruns). `MergeFailure`/`refusal()` (`failure.js`) for the three new refusal codes, matching the exact shape of the existing pre-rebase `CI_FAILED` catch block at `merge.js:907-919`, which I mirror rather than inventing a new error path. `mergeableNow()`'s injectable-`sleep`-poll-loop pattern (`merge.js:800`) for the new wait's shape.

**Simplest sufficient approach:** poll GitHub's real `statusCheckRollup` for the exact pushed SHA (not the gate's own best-effort `postGateStatus`, which the parked attempt leaned on per finding #3) until the required names are all green, fail, or time out. No new "infra vs. code" classification layer — the two parked attempts that tried to build one got the dedup wrong twice; reusing `checkRuns()`'s already-tested dedup avoids reinventing it a third time.

**Resources:** adds at most one `gh pr view` call every 30s for up to 65 minutes only on a gated merge that actually rebased (the common path — PRs already up to date with main are untouched, per AC1's "with a rebase" scoping). Fails open (returns immediately) when there's nothing to wait on (`sha` missing, or no `.github/required-checks.json`), same convention as every other metadata check in this file — this also means the large majority of existing `merge.test.js` fixtures (whose mocked `rebaseAndRetestFn` resolves `{ok:true}` with no `sha`) need no changes at all.

**Phone-OS direction:** none directly — this is merge-pipeline correctness, a precondition (north star 2: main stays green, nothing breaks silently) rather than a step toward the phone-OS goal.

**User capability:** removes a failure mode that would otherwise block *every* gated merge once branch protection goes on (blocking #826), with no human babysitting — strictly more automated, not more passive, since the alternative today is a human discovering "Approve" silently failed after turning protection on.

**Checked against the ticket's own stated fit:** none given in the issue body; nothing to correct.

## Tests to write first

In `dashboard/test/ci_status.test.js`:
1. `requiredChecksState`: all required names passing → `passing`; one failing (and one of `FAILURE`/`CANCELLED`/`TIMED_OUT`) → `failing` naming it; one still queued/running → `pending` naming it; a required name **absent from the rollup entirely** → `pending` (not silently passing) — covers "a required name CI never reports."
2. `requiredChecksState` dedup: a stale `CANCELLED` entry plus a fresher `FAILURE` for the same name → `failing` (not stuck `pending`) — finding #2, bullet 1. A stale `FAILURE` plus a fresher `CANCELLED` → still correctly resolves off the fresher entry — finding #2, bullet 2, proving the result follows *recency*, not array order, either direction.
3. `waitForRequiredChecks`: resolves on the first poll when already passing; polls (via injected `sleep`) through one pending read then resolves once the second read passes; throws `CI_FAILED` naming the check the moment one fails, without polling further; throws `CI_TIMEOUT` naming whichever names are still pending once `timeoutMs` elapses, never looping forever (misuse: "a check that never reports").
4. `waitForRequiredChecks` race (finding #1): first poll reports the **pre-push** head SHA → tolerated, keeps polling, succeeds once it reports the pushed SHA. A later poll reporting a **third**, different SHA → throws `HEAD_MOVED`, naming neither `CI_FAILED` nor `CI_TIMEOUT` (misuse: "a cancelled run (a newer push)").
5. `waitForRequiredChecks` resilience: `exec` throwing (rate limit / GitHub error) on some polls never throws itself and never short-circuits open — it keeps polling and still reaches `CI_FAILED`/`CI_TIMEOUT`/success correctly (misuse: "GitHub returning errors or rate limits while the gate waits").
6. `waitForRequiredChecks` fails open immediately when `sha` is falsy or `names` is empty (misuse: bad/missing input from the caller; also what keeps this from touching most of `merge.test.js`).

In `dashboard/test/merge.test.js`:
7. `rebaseAndRetest` (real git, existing `realExec` fixtures): successful push now also returns a `sha` matching `git rev-parse HEAD` in the pushed branch — update the ~6 existing `toEqual({ ok: true })` / `toMatchObject({ ok: true, merged: true })` assertions (lines ~489, 548, 585, 970, 1391, 1408, 1429, 1453) to also expect a real SHA, since this is a genuine, intentional contract change (not a workaround).
8. `mergePrUnqueued` integration, AC1: `rebaseAndRetestFn` resolves `{ ok: true, sha }`; `exec` answers `gh pr view --json headRefOid,statusCheckRollup` with that `sha` and all required names passing → merges (`result.merged === true`), and `gh pr merge` is called only after the wait resolves.
9. AC2: same setup but one required name fails → `{ merged: false, reengaged: true, code: 'CI_FAILED' }`, `reengage` called once naming the check, `gh pr merge` never called.
10. AC3: required names never appear/stay pending past a short injected `timeoutMs` → rejects with `MergeFailure` `code: 'CI_TIMEOUT'`, `reengage` **not** called (not sent back), `gh pr merge` never called.
11. Edge cases mirrored from the existing pre-rebase `CI_FAILED` handling (misuse: "a person's mistakes" / unlinked PRs): a `CI_FAILED` from the wait with `ticketNumber === null` rethrows the raw `MergeFailure` instead of calling `reengage`; a `HEAD_MOVED` thrown mid-wait rethrows uncaught (not treated as `CI_FAILED`) with `reengage` not called.
12. A PR that is only `behind` main with no shared files (`gate: false`) never calls the new wait at all (no `gh pr view --json headRefOid,statusCheckRollup` call) — confirms AC1's "with a rebase" scoping and that the untouched fast path stays untouched.

## Decisions

None needed. The timeout (65 min), poll interval (30s), and refusal actions (`CI_FAILED`→reengage, `CI_TIMEOUT`/`HEAD_MOVED`→escalate/approve-again) all follow directly from documented precedent already in this repo (marvin#1099's own "median 10 min, up to 65" CI figure; the existing `CI_PENDING`/`GATE_INFRA` convention of never auto-sending-back an inconclusive result) rather than open product choices.

## Task List

1. `ci_status.js`: add `requiredChecksState(rollup, names)`, built on the already-deduped `checkRuns()`.
2. `ci_status.js`: add `waitForRequiredChecks(prUrl, exec, { sha, names, sleep, now, timeoutMs, intervalMs })` with exported `CI_WAIT_TIMEOUT_MS` (65 min) / `CI_WAIT_INTERVAL_MS` (30s) constants; implements the pre-push-SHA tolerance (finding #1), the `HEAD_MOVED`/`CI_FAILED`/`CI_TIMEOUT` refusals, and fails open on no `sha`/no `names`.
3. Write the `ci_status.test.js` cases above (items 1–6) against that new code.
4. `merge.js` `rebaseAndRetest`: after the successful push, `git rev-parse HEAD` in the scratch clone and include `sha` in both success return paths (plain rebase and the `mergeInstead` fallback).
5. Update the existing `rebaseAndRetest` assertions in `merge.test.js` (item 7) for the new `sha` field.
6. `merge.js`: import `requiredCheckNames, waitForRequiredChecks` from `ci_status.js`; track a `postRebaseSha` set from `result.sha` when the gate ran; after `stage('merging','started')`/`progress('merging','running')`, call `waitForRequiredChecks` when `postRebaseSha` is set, with a catch block mirroring the existing pre-rebase `CI_FAILED` handler (reengage only when `ticketNumber !== null`, rethrow otherwise).
7. Write the `merge.test.js` integration cases above (items 8–12).
8. Run the full dashboard test suite (`npx vitest run` in `dashboard/`), not just the touched files, per the full-suites-before-merge rule.