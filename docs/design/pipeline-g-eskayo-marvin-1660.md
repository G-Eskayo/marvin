## North-star fit

**Reuses before adding anything:**
- **Test-slot exclusivity** (`lib/test_slot.py` `slot()`, held via `dashboard/webhook-server/test_slot.js` `holdTestSlot`) — already the single lock that serializes every test run on a machine, merges first (marvin#940). `_defaultRunTests` (`dashboard/webhook-server/merge.js:249-313`) already holds this slot across its whole checks loop before releasing it in a `finally`. Running the new stress reps *inside* that same held span, before release, is what answers "two gate runs at once must not starve each other" — no new locking code, because the existing lock already forbids two test runs (merge or otherwise) on one machine at the same time.
- **Optional extra-runner hook pattern** (`makeBoxRunner`/`noBoxRunner`, `merge.js:180-205`, wired only through `marvinRunTests` at `merge.js:490-491`) — the model for adding a `stress` hook to `_defaultRunTests`, defaulted to a no-op for other projects' `ctx.runTests` (`defaultGateContext`, `merge.js:674-704`), and wired for real only through `marvinRunTests`.
- **Changed-file diffing** — the exact `git diff --name-only origin/<base> HEAD` call already used in `rerunnable` (`merge.js:544`), plus the existing test-file regexes (`affected_tests._TEST` for Python, `merge.js`'s `TEST_FILE` for vitest), instead of inventing a new diffing mechanism.
- **Failure classification by header** (`summarizeGateFailure`, `dashboard/webhook-server/failure.js:148-181`, which already dispatches `REBASE_CONFLICT`/`GATE_INFRA`/`GATE_TESTS_FAILED` by matching the start of the reason text) — extended with one more header (`GATE_FLAKY`), so the whole existing send-back/`reengage`/`recordFailureFn` pipeline in `mergePrUnqueued` (`merge.js:1034-1046`) handles it with no new branch logic beyond one `recordFlaky` call.
- **Flaky bookkeeping** (`recordFlaky`, `failure_log.js`, already called at `merge.js:1051` for the existing "failed once, passed on rerun" tolerance) — reused so a stress-caught flake also lands in `~/.claude/logs/flaky-tests.jsonl`, feeding #967's daily ticket-filer instead of a second log.
- **Progress plumbing** (`MERGE_STAGES` + `mergeRuns`, `dashboard/src/lib/merge_progress.js`, rendered generically by `MergeProgress.jsx` with no per-stage UI code) — one new array entry (`'stress'`) is the entire Workshop-view change required by AC3; no new component.
- **Modular webhook-server file** pattern (`test_slot.js`, `ci_status.js`, `ui_evidence.js`, `decisions_gate.js`, each a focused module imported by `merge.js`) — the new logic goes in its own `dashboard/webhook-server/stress_check.js`, not grown onto the already-1247-line `merge.js`.

**Simplest sufficient approach:** reruns via a plain bounded loop, which the ticket itself allows ("(or a loop)"), rather than adding `pytest-repeat` (not currently a dependency) or depending on vitest's `--repeat`/`repeats` (unconfirmed on the installed `vitest@2.1.1`, `dashboard/package.json`). The CPU load generator is a new ~30-line stdlib-only script (`multiprocessing`, no new pip/npm dependency) that self-terminates on its own clock, so an orphaned process from a crashed webhook can never run forever — matching the orphan-safety reasoning already used for gate clones (`sweepGateClones`, `merge.js:391-424`).

**Resource cost:** adds machine CPU-minutes only when a PR touches test files, capped at a few minutes, and is skipped entirely otherwise (AC4) — zero cost for the common PR. No LLM/token cost; pure CI compute on whichever Mac runs the gate.

**More capable, not more passive:** pure infrastructure — it catches exactly the kind of timing-only flake (#1652: `test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` straddling a minute boundary under load) that today only surfaces on GitHub's slower runners after merge, forcing Gil into main-red firefighting. Automating the catch, with full evidence in the send-back, keeps him out of that loop without hiding anything from him — a real failure still reaches him through the existing PR/ticket flow.

---

## Tests to write first

1. **#1652-style minute-boundary flake, under load, is caught** — a synthetic test file that fails only when its internal clock-sensitive assertion straddles a time boundary; stress it with reps+load and assert it is reported as flaky `k of N`, not silently passed.
2. **Same case, but the time cap is hit before enough reps ran** — assert the step stops early, says plainly it could not run the full N (a documented, stated limit — not a false "clean" pass).
3. **Two gate runs "at once" on one machine** — second run blocks on the existing `test_slot.py` lock while the first's stress phase (with its load generator) is still inside its held slot; assert the second's eventual verdict is unaffected by the first's load (reuses `test_slot.py`'s existing exclusivity; the test proves the new step doesn't bypass it).
4. **AC1** — a PR whose new test fails ~1 of 5 reps under load is sent back with a `GATE_FLAKY`/"flaky: `<test>` failed k of N runs" reason, not merged.
5. **AC2** — a PR with stable new/changed tests completes the stress step within the stated cap (assert wall-clock bound, not just "it passed").
6. **AC3** — `MERGE_STAGES` includes the new stress stage and `mergeRuns`/`MergeProgress.jsx` render it like any other stage (a progress-event test, reusing the existing stage-reducer test pattern in `dashboard/test/merge_gate_progress.test.js`).
7. **AC4** — a PR touching no test files skips the step (`progress('stress', 'skipped', ...)`), with zero load-generator spawn.
8. **Bad/malformed input** — a changed "test" file with a syntax error: the stress step reports it distinctly (not silently skipped, not mis-filed as `GATE_INFRA`).
9. **Empty input** — a changed test file with no test functions collected: skip cleanly, no crash, no false flaky report.
10. **Huge input** — a PR touching 50 test files: sampling kicks in, capped count is logged ("sampled 8 of 50"), total runtime still respects the cap.
11. **Each dependency failing:**
    - `git diff` fails/unavailable inside the scratch worktree → stress step fails open (skips, logs, does not block the PR on its own merits).
    - The load generator fails to spawn (e.g. `multiprocessing` blocked) → reps still run, unloaded, and the step says so.
    - pytest/vitest itself fails for an infra reason mid-stress (e.g. "no space left on device") → classified `GATE_INFRA`, never a code-fault send-back.
12. **Repeats run serially, not concurrently with each other** — a test asserting the N reps are sequential inside the one held slot (the load generator, not parallel reps, supplies the "slow runner" effect); a crash in rep 2 doesn't skip or mis-count rep 3.
13. **Wrong permissions** — the process can't fork children at all: degrades to "no load", never blocks the merge on that alone.
14. **Stale state / a person's mistake** — a load-generator process started with `--seconds S` outlives its parent (webhook killed mid-run); assert it still exits on its own by its own deadline, so a repeated crash-restart cycle can't accumulate CPU hogs (mirrors `sweepGateClones`'s orphan reasoning).
15. **Repeated approve of the same PR mid-stress** — the existing merge latch (`createMergeLatch`) still refuses the second Approve; the new stress phase is fully inside the existing gated flow, not a side channel around it.
16. **Stable test-name identity across reps** — a parametrized/flaky test reported with slightly different per-run labels is still grouped and counted as one test in the "k of N" message, not fragmented into several near-duplicate lines.

---

## Decisions

<!-- marvin:decisions -->
### scope: Which projects does the stress step cover?
- [ ] A: marvin's own gate only, for now (Python via `lib/affected_tests.py`'s file set, dashboard via vitest). Other projects' `ctx.runTests` (`defaultGateContext`) is untouched until they opt in.
- [ ] B: Every project merged through the dashboard, via a new field on each project's profile (`lib/project_profile.py`) saying how to collect and rerun its own tests — bigger scope, in this same PR.

### strikes: Do stress-caught flakes count against a ticket's failure-breaker strikes?
- [ ] A: Count them like any other `GATE_TESTS_FAILED` send-back (`recordFailureFn`) — a new test that's flaky under load is still the ticket's problem to fix.
- [ ] B: Exempt them from strikes, same spirit as the existing "failed once, passed on rerun" case (`merge.js:1047-1053`, which is kept out of the failure log on purpose) — only logged to `flaky-tests.jsonl` for #967's own tracking, never penalizing the ticket's count.

---

## Task List

1. [ ] Write the failing tests above (new `lib/tests/test_cpu_load.py`, new `dashboard/test/merge_gate_stress.test.js`, extensions to `dashboard/test/merge_gate_progress.test.js` and to `failure.js`'s existing test file for the new `GATE_FLAKY` header).
2. [ ] Add `lib/cpu_load.py`: a bounded, self-terminating CPU load generator (stdlib `multiprocessing` only, no new dependency): `cpu_load.py start --seconds S [--cores N]`, each child process stops itself at its own deadline regardless of its parent.
3. [ ] Add `dashboard/webhook-server/stress_check.js`: collect added/changed Python+vitest test files in the scratch worktree (reusing the `rerunnable` diff pattern and the existing `_TEST`/`TEST_FILE` regexes), cap and log sampling, run reps inside a wall-clock deadline (stop early and say so on cap), start/stop the load generator around the reps, and return a structured `{ ok, flaky, sampled, cappedEarly, skipped }`.
4. [ ] Extract a shared `failingTestsIn(text)` helper out of `failure.js`'s `summarizeGateFailure` test-name-extraction loop (pure refactor) so `stress_check.js` reuses the same pytest/vitest parsing instead of duplicating it.
5. [ ] Wire `stress_check.js` into `_defaultRunTests` (`merge.js`) as a new optional `stress` parameter (default no-op, mirroring `noBoxRunner`), run after the checks loop succeeds and before `slot.release()`. On a flaky result, throw an Error with a new recognizable header (`Stress check failed after rebasing onto ${base}:`) listing `flaky: <test> failed k of N runs` per test plus a capped output tail.
6. [ ] Wire the real stress runner only through `marvinRunTests`, matching how `makeBoxRunner()` is wired today; leave `ctx.runTests` untouched pending the `scope` Decision.
7. [ ] Teach `summarizeGateFailure` to recognize the new header and return `code: 'GATE_FLAKY'`.
8. [ ] In `mergePrUnqueued`, when `summary.code === 'GATE_FLAKY'`, call `recordFlaky` in addition to the existing generic `recordFailureFn`/`reengage` send-back path (gated by the `strikes` Decision's answer for whether `recordFailureFn` also fires).
9. [ ] Add a `'stress'` entry to `MERGE_STAGES` (`dashboard/src/lib/merge_progress.js`) between `'tests'` and `'merging'`; add matching `progress('stress', ...)` calls (running/done/skipped/failed) from the new step.
10. [ ] Add a stress-stage detail label alongside the existing `CHECK_DETAIL` map.
11. [ ] Run the full local suite (Python + dashboard vitest) green, then open the PR with the Decisions section above and `Closes #1660`.