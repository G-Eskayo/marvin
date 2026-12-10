## North-star fit

**Reuses before adding anything new:**
- `lib/test_slot.py` / `test_slot.js` `holdTestSlot` (merge.js:247, already acquired/released around `_defaultRunTests`'s normal suite, merge.js:282-312) — the new stress step takes the **same** machine-wide slot for its own duration, so two gate runs on the Mini already can't starve each other: `slot.lock` is taken exclusively for merge *and* non-merge runs alike (`lib/test_slot.py` `slot()`), which is exactly the ticket's "two gate runs at once" break case, satisfied by reuse rather than new locking code.
- `dashboard/src/lib/merge_progress.js` `MERGE_STAGES` / `mergeRuns()` (merge.js consumer: `MergeProgress.jsx`) — fully generic over stage keys; adding one entry (`['stress', 'Stress-testing new tests']`) is the *entire* UI change needed to satisfy "the Workshop merge view shows the stress step."
- `rebaseAndRetest`'s existing `rerun` opt-in parameter and its `names.length ? ... : []` null-pattern (merge.js:566, 620) — the new `stress` parameter follows the identical shape: `null`/`undefined` for other-project (`ctx`) PRs, a real function only on marvin's own branch, matching the **exact existing precedent** that `rerunFailingTests` is already marvin-only (ctx branch omits it at merge.js:995-997). No new per-project opt-in mechanism.
- `rerunnable()`'s git-diff-against-base pattern (merge.js:537-550) and `mainChanges()` (merge.js:119-128) — reused to find the PR's own added/changed test files; same `git diff --name-only` shape, same fail-safe `catch { return [] }`.
- `failure.js` `summarizeGateFailure`'s text-sniffing extension pattern (the `REBASE_CONFLICT` branch is exactly "one more header prefix → one more code") — reused to add a `GATE_FLAKY_PR_TEST` branch instead of inventing a parallel code-passing contract. Its inline `FAILED <id>` extraction loop (failure.js:156-171) is factored into an exported `failingTestNames()` and reused by the stress step, instead of writing a second regex.
- `mergePrUnqueued`'s existing generic failure path (`stage('gate','failed',...)`, `recordFailureFn`, `reengage({..., comment: summary.comment})`, merge.js:1034-1045) — handles the new code with **zero control-flow changes**, because the new branch only changes what `summarizeGateFailure` returns, not how the caller reacts.
- `lib/tests/test_test_slot.py` and `dashboard/test/test_slot_gate.test.js` — the CLI-and-fake-hold test idiom they establish is mirrored for the new load generator and stress step.

**Why this is the simplest sufficient shape:** the ticket itself says "`pytest -n` / `pytest --count` (or a loop)". `pytest-repeat` isn't installed (`requirements-test.txt` has only `pytest`, `pytest-timeout`, `pytest-xdist`), and vitest 2.1.1 has no CLI `--repeat` flag to lean on — adding either would be a new dependency for no real gain. A Node-side loop re-invoking the exact same `pytest <file>` / `npx vitest run <file>` commands `rerunFailingTests` already knows how to run, N times, is the form the ticket explicitly sanctions and needs no new package.

**Where it spends/saves resources:** spends a bounded few minutes of CPU on the Mini only for PRs that touch tests (skipped otherwise), in exchange for catching timing/order-dependent flakes locally instead of letting GitHub's slower runners discover them after merge (the actual main-red cost this ticket exists to cut). No new dependency, no new daemon, no new lock file — one new small Python CLI script (`lib/load_generator.py`) in the same shape as `test_slot.py`.

**Phone-OS direction:** neutral.

**More capable or more passive:** more capable — the gate catches a class of bug before Gil ever sees main turn red, closing a loop that currently costs him a fix-forward ticket each time.

**Does a north star argue against it?** No, but it's in direct tension with "minimise resources" if left unbounded — hence the explicit sample cap and wall-clock cap below, not optional extras.

No owner Decisions are needed: the ticket already fixes the shape (default 5 repeats, "a few minutes", sample-if-too-many) and the remaining choices are small tuning constants (exact minute cap, exact sample size, exact load-generator worker count), cheap to retune later via one constant each. I'm picking concrete values below and flagging them as my own call, not Gil's.

My calls: `STRESS_REPEAT_COUNT = 5`, `STRESS_TIMEOUT_MS = 5 * 60_000` (5 min, well inside the 40-min `GATE_TIMEOUT_MS`), `STRESS_SAMPLE_MAX = 8` changed test files, load generator = `max(1, cpus - 2)` busy workers (leaves one core for the test process itself, one for everything else).

## Design

**New file `dashboard/webhook-server/stress_test.js`:**
- `changedTestFiles(headRef, exec, cwd, base)` — `git diff --name-only --diff-filter=AM origin/${base}...HEAD`, filtered to python test files (reuse the `test_[^/]*\.py$` fragment already in merge.js's `RULE_FILE`) and vitest test files (reuse the existing `TEST_FILE` regex), fails safe to `[]` on any git error.
- `STRESS_REPEAT_COUNT`, `STRESS_TIMEOUT_MS`, `STRESS_SAMPLE_MAX`, `STRESS_FLAKY_HEADER` (exported constants/marker).
- `stressChangedTests(cwd, exec, progress, base, { holdSlot = holdTestSlot, loadGen = defaultLoadGenerator, count, timeoutMs, sampleMax } = {})`:
  1. `changedTestFiles(...)`; empty ⇒ `{ skipped: true }`.
  2. Sample (deterministic sort + slice) if over `sampleMax`; record `sampled`/`totalChanged`.
  3. Acquire the slot (`holdSlot(['hold', '--merge', '--what', 'merge gate: stress'])`); a `held: false` answer never blocks (same tolerance as `_defaultRunTests`).
  4. Start the load generator (best-effort; its own failure to start is logged, never thrown — the stress runs just proceed unloaded and the report says so).
  5. Loop up to `count` repeats × selected files, checking the wall-clock budget before each iteration; stop early (and say so) once `timeoutMs` is spent.
  6. On each failing run, extract names via `failingTestNames()` (new export from `failure.js`, factored out of `summarizeGateFailure`'s loop) and tally a `Map<name, failCount>`.
  7. Always stop the load generator and release the slot in a `finally`, even on throw/abort.
  8. Any tallied `failCount > 0` ⇒ `{ failed: true, reason: STRESS_FLAKY_HEADER + formatted report ("- `name` failed k of 5 runs" + last output tail) }`. Nothing failed ⇒ `{ failed: false, stressed: { tested, count, sampled, totalChanged } }`.

**New file `lib/load_generator.py`** (CLI shaped exactly like `test_slot.py`'s `hold`): `load_generator.py run --workers N` spawns N child busy-loop processes and blocks on stdin, printing `started`; closing stdin or SIGTERM kills the whole process group. Each child also carries its own `--max-seconds` safety cap (defence in depth against an orphaned parent, same spirit as the GATE_CLONE sweep's "nothing leaks forever" rule).

**`dashboard/webhook-server/failure.js`:**
- Factor the `FAILED <id>` / `TEST_NAME_PATTERNS` loop into exported `failingTestNames(text)`; `summarizeGateFailure` calls it unchanged.
- Add one branch: text starting with `STRESS_FLAKY_HEADER` ⇒ `code: 'GATE_FLAKY_PR_TEST'`, `comment` = the text verbatim (it's already a fully-formed report), `failingTests` parsed from its own `- \`name\` failed k of N runs` lines.

**`dashboard/webhook-server/merge.js`:**
- `rebaseAndRetest` gains a 12th parameter `stress = null`. After `progress('tests', 'done')` and before building `pushArgs`: if `stress`, call it; `skipped` ⇒ `progress('stress','skipped', ...)`, nothing else changes; `failed` ⇒ return `{ ok: false, reason }` (no push — identical early-return shape the function already uses); otherwise fold `stressed` info into the existing `{ ok: true, ...(flaky?...), ...(merged?...) }` return and `progress('stress','done', { detail: ..., logDetail: true })`, including the documented-limit caveat line when nothing failed.
- Both `rebaseAndRetestFn(...)` call sites in `mergePrUnqueued`: the marvin-only branch passes `stressChangedTests`; the `ctx` (other-project) branch passes nothing (same precedent as `rerunFailingTests` today).
- The `!gate` skip loop (`for (const s of ['rebasing','installing','tests'])`) gains `'stress'`.
- The gate-passed stage detail (merge.js:1047-1056) gains a branch for `result.stressed`, appending the stress summary (and the documented-limit caveat) to the existing `stage('gate','passed', ...)` detail — no new PR comment on the pass path, to avoid noise; sampling, when it happened, is called out there too, satisfying "take a sample and say so."

**`dashboard/src/lib/merge_progress.js`:** insert `['stress', 'Stress-testing new tests']` into `MERGE_STAGES` between `'tests'` and `'merging'`.

## Tests first

**From "How we'll try to break it":**
1. *Minute-boundary / #1652 case* — can't deterministically force a real timing bug, so the testable contract is the **documented limit**: when the stress step passes, the stage detail / success report text includes a caveat (e.g. "doesn't catch every kind of flake, such as one tied to a specific moment"). Test: a fully-passing stress run's returned `stressed` detail string contains that caveat.
2. *Two gate runs at once on the Mini* — fake `holdSlot` capturing call order (mirroring `test_slot_gate.test.js`'s `hold` spy): `stressChangedTests` acquires the slot before starting the load generator/test loop and releases it in a `finally` even when a repeat throws; order asserted `['hold', ...runs, 'release']`.

**From the acceptance criteria:**
3. A PR whose new test fails 1 of 5 repeats under load ⇒ `rebaseAndRetest` returns `{ ok: false, reason }` containing `` `name` failed 1 of 5 runs ``, and `mergePrUnqueued` sends it back (`reengage` called, `merged: false`), never merges.
4. A PR with stable new tests ⇒ gate passes, and the elapsed stress time (counted exec calls × fake delay) never exceeds `STRESS_TIMEOUT_MS`; a slow fake exec that would overrun the budget causes early stop with a "stopped early" note, not a hang.
5. The Workshop merge view shows the step: `MERGE_STAGES`/`mergeRuns()` snapshot test updated to include `'stress'`; a `rebaseAndRetest` run with a real stress function emits `progress('stress', 'running'/'done', ...)` events.
6. A PR with no test-file changes ⇒ `changedTestFiles` returns `[]`, stress returns `{ skipped: true }`, `progress('stress','skipped', ...)` fires, and no load-generator/extra pytest/vitest `exec` calls happen at all.

**Additional misuse the ticket's list didn't name:**
7. *Malformed*: a changed test file that fails to even collect (syntax error) ⇒ `failingTestNames` doesn't throw on unparseable output; the PR is still sent back with a sane (if generic) message, never a crash of the merge.
8. *Huge*: more than `STRESS_SAMPLE_MAX` changed test files ⇒ sampled deterministically, and the success/failure report states "sample of X of Y changed test files."
9. *Dependency failing (load generator)*: `load_generator.py` missing/unspawnable ⇒ the stress repeats still run (unloaded), and the report says the load generator didn't start — never silently claimed as "under load," never blocks the merge.
10. *Dependency failing (test slot)*: `holdSlot` returns `held: false` (lock busy/python missing) ⇒ stress step still proceeds, same tolerance `_defaultRunTests` already has.
11. *Stale state / wrong permissions*: `git diff` against base fails in the scratch clone (bad ref, shallow clone) ⇒ `changedTestFiles` fails safe to `[]`, step is skipped, never throws into the merge.
12. *A person's mistake*: a changed test marked `skip`/`xfail` ⇒ never counted as a failure across the N runs (confirms the tally only counts real `FAILED`/`FAIL` lines).
13. *Repeats/concurrency*: the load generator's children are confirmed killed (process group signal) before `stressChangedTests` returns, so a second call run immediately after in the same test doesn't inherit leftover busy-loop processes.
14. *Gate abort mid-stress*: the outer 40-minute `AbortController` fires while a repeat is in flight (the same `gateExec`-wrapped `exec`) ⇒ the stress step's `finally` (slot release, load-generator teardown) still runs.
15. **Python side** (`lib/tests/test_load_generator.py`, mirroring `test_test_slot.py`): `run --workers N` spawns exactly N children; closing stdin kills them all within a bounded time; each child's own `--max-seconds` safety cap fires even if the parent is SIGKILLed (no orphaned busy loop survives past that cap); `--workers 0`/negative is rejected or clamped, never spawns zero and hangs silently.

## Task List

1. `lib/load_generator.py` + `lib/tests/test_load_generator.py`: CLI (`run --workers N`), process-group spawn/kill, per-child `--max-seconds` safety cap.
2. `dashboard/webhook-server/failure.js`: factor out `failingTestNames()`; add `GATE_FLAKY_PR_TEST` branch + `STRESS_FLAKY_HEADER` marker to `summarizeGateFailure`.
3. `dashboard/webhook-server/stress_test.js` (new): `changedTestFiles()`, `stressChangedTests()`, constants, default load-generator wiring (spawn/kill `lib/load_generator.py`).
4. `dashboard/test/stress_test.test.js` (new): tests 1, 2, 3 (partial), 6-13 above, using real git fixtures in the `gate_flaky_rerun.test.js` style plus fake `exec`/`holdSlot`/`loadGen`.
5. `dashboard/webhook-server/merge.js`: add `stress` param to `rebaseAndRetest`; insert the stress call before the push; wire both `rebaseAndRetestFn` call sites (marvin-only gets it, `ctx` branch doesn't); extend the `!gate` skip loop; extend the gate-passed stage detail for `result.stressed`.
6. `dashboard/webhook-server/stress_test.js`/`merge.js` tests for 4, 5, 14 (timeout/budget enforcement, progress-event emission, abort-safety) — extend `dashboard/test/gate_flaky_rerun.test.js` or the new test file with `rebaseAndRetest`-level cases analogous to its existing ones.
7. `dashboard/src/lib/merge_progress.js`: add `['stress', 'Stress-testing new tests']` to `MERGE_STAGES`.
8. `dashboard/test/merge_progress.test.js`: update the `MERGE_STAGES` label snapshot (line 13) to include the new stage.
9. Full suite run (Python + dashboard) before marking done, per the no-hand-merge-without-full-suites rule.