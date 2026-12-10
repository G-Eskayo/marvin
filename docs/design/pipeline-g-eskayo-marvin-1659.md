## North-star fit

**Reuses, before adding anything:**
- `lib/rule_checks.py`'s existing "Rules" check shape — `secret_hits`/`decisions_problems` style pure functions wired into `pre_commit()` and `ci()`, both already required (`.github/required-checks.json` id `"rules"`, `where: "both"`) and already gated on `_added_lines()` (added/changed lines only). The new timing check is a fourth category in this same file, not a new mechanism.
- `lib/decisions_check.py`'s module shape (pure `refusal`/`scan`-style function, stdlib only, fails open on its own errors) as the template for the new `lib/timing_check.py`.
- `lib/tests/conftest.py`'s existing autouse-fixture pattern (redirect `CACHE_DIR`/`CHROMA_PATH`/etc. to `tmp_path`) is already the fix for "real shared caches" — the Rules check's 4th pattern is a static backstop for the exact thing these fixtures already do at runtime, and `#1534`'s conftest fixture is the template for any future file-specific redirect, not something this ticket re-does.
- `dashboard/test/support/temp_home.js` + `assert_temp_home.js` is the JS analogue of the same cache-isolation convention (already fails closed on real `HOME`).
- `merge_gate_progress.test.js:379`'s local `const waitFor = async (cond, ms=3000) => { while (!cond() && Date.now()<end) await sleep(20); return cond() }` is the one existing JS "poll a condition" implementation — its exact semantics (check-then-final-recheck) become the shared `wait_until`/`waitUntil` implementation in both languages, rather than inventing a new one.
- `lib/gh_budget.py`'s `record(state, caller, now, config)` already takes `now` as a parameter (pure, injectable) — the "injectable clock" only needs to reach the one real call site in `bin/gh` (`now = time.time()`), not gh_budget.py itself.

**Simplest sufficient approach:** one new pure-function module (`lib/timing_check.py`) wired into the existing Rules check, one shared poll helper per language placed where pytest/vitest already put tests on `sys.path` (no new sys.path plumbing), and a single injected-clock env var at the one real-time read that makes `test_gh_gate.py`'s per-minute test race the wall clock. No new CI wiring, no new check id, no new fixture mechanism.

**Resources:** adds ~2 small stdlib-only modules and a handful of regex checks that run in the sub-second budget the pre-commit hook already has (`run_rule_tests` must stay under 60s; this check is cheaper than the node-based decisions check it sits beside). Removes ~4 duplicated poll loops. Net code shrinks.

**Capability:** this stops a recurring category of main-red incidents (#1003, #1144, #1495, #992, #1156, #1652) at commit time instead of after a GitHub-runner-speed failure reaches Gil — it makes MARVIN more self-reliant on its own merge pipeline, not Gil doing less of anything he wants to keep doing.

## What I found already fixed vs. still broken

- `gh_budget.py`'s own unit tests (`lib/tests/test_gh_budget.py`) already pass an explicit `NOW` constant — no real-time dependency there.
- The actual wall-clock-racing test is `lib/tests/test_gh_gate.py::test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` (line 336): it makes 4 **real** `bin/gh` subprocess calls "rapidly" and asserts all 4 land in the same per-minute bucket. `bin/gh`'s `now = time.time()` (line 400) has no override, so a run straddling a minute boundary is exactly the "#1652"-shaped flake the ticket names. This is the concrete AC4 target.

## Decisions

None. Every choice below is resolvable from existing precedent or is a plain false-positive-avoidance call, not a fork needing Gil's button:
- Scope to filenames matching `test_*.py` / `*_test.py` / `*.test.{js,jsx,ts,tsx}` / `*.spec.{js,ts}` (not "anything under a tests/ directory"), so the new helper modules (`lib/tests/wait_until.py`, `dashboard/test/support/wait_until.js`) and `conftest.py` are never self-flagged.
- Bare `subprocess.run(..., timeout=N)` is **never** flagged (only literal `time.sleep(`/`asyncio.sleep(`/aliased-sleep-import/`setTimeout(` calls are) — flagging timeout kwargs generically would hit dozens of legitimate existing calls in this suite itself (including `rule_checks.py`'s own tests).

## Tests to write first

Against the real collaborator (`git`, real temp repos, real `git commit`) exactly as `lib/tests/test_rule_checks.py` already does — no mocking of git.

**New `lib/tests/test_timing_check.py`** (fixture literals built via string concatenation, same trick `test_rule_checks.py`'s `KEY` uses, so this file's own source never trips the check it tests):
1. An added `time.sleep(2)` line in a `test_*.py` file is flagged, message names `wait_until`.
2. A file with an old, unchanged `time.sleep(2)` — only an unrelated line added — passes.
3. `# timing-ok: <reason>` on the offending line allows it, and the reason appears in the output.
4. `asyncio.sleep(1)` is flagged the same way.
5. `from time import sleep as nap` (an aliased import) is flagged on the import line itself.
6. `setTimeout(resolve, 500)` added in a `*.test.js` file is flagged, naming the vitest helper.
7. `datetime.now().minute` / `new Date().getSeconds()` added in a test file is flagged (wall-clock boundary).
8. A literal `~/.claude` / `Path.home() / ".cache"` added in a test file is flagged, naming the conftest/temp_home redirect.
9. A sleep added in **production** code (not a test-shaped filename) is never flagged (the stated false-positive case).
10. `subprocess.run(cmd, timeout=30)` with no sleep call is never flagged (timeout kwarg ≠ a wait).
11. A corrupt/binary diff, a deleted file, and an empty added-lines list all return no problems, never crash.
12. `rule_checks.ci()` with no base scans nothing for timing (old code never blocks; matches test 2's intent at the CI layer).
13. `rule_checks.pre_commit()` with `MARVIN_COMMIT_KIND=auto-sync` skips the timing check (same bucket as `decisions`).
14. `rule_checks.ci()` with a base finds a timing violation added between base and HEAD and fails with `rc=1`.

**`lib/tests/wait_until.py`** (new shared helper) — covered indirectly by the four migrated suites below plus a direct unit test:
15. `wait_until` returns `True` as soon as `cond()` turns true, without waiting out the full timeout.
16. `wait_until` returns `False` once `timeout` elapses with `cond()` never true.
17. `wait_until` polls at `interval`, not faster (a counting `cond` stays below a bound in a fixed window).

**`dashboard/test/support/wait_until.js`** mirrors 15–17 for the vitest equivalent.

**Migrated suites** (`test_job_hooks.py`, `test_test_slot.py`, `test_memory_guard.py`, `test_dispatch_fallback.py`, `merge_gate_progress.test.js`): no new test bodies — their existing tests must keep passing unchanged after the local `wait_for`/`_wait_for`/`waitFor` definitions are deleted and call sites point at the shared helper. A diff that changes behavior here without a test changing is the failure case north star 1 cares about.

**`bin/gh` injectable clock** (new tests in `lib/tests/test_gh_gate.py`):
18. `MARVIN_FAKE_NOW=<epoch>` makes the gate use that value instead of `time.time()` for the budget/cooldown decision (unit-level, via the module's own `main`/decide path if testable, or an end-to-end run asserting the logged `"t"` equals the injected value).
19. `test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` rewritten to pass the **same** injected `MARVIN_FAKE_NOW` to all 4 calls — deterministic, no longer racing a real minute boundary. (This directly satisfies AC4.)
20. Without `MARVIN_FAKE_NOW` set, the gate still uses the real clock (no behavior change for every other caller).

## Task List

1. **`lib/timing_check.py`** (new): `TEST_PATH_RE`, pattern set (sleep/aliased-sleep-import, `setTimeout`, clock-boundary, shared-cache literal), `TIMING_OK_RE`, and `scan(added: list[tuple[str,int,str]]) -> tuple[list[str], list[str]]` returning (blocking messages naming the right helper, allowed/`timing-ok` notes).
2. **`lib/rule_checks.py`**: generalize `_added_lines(repo)` to `_added_lines(repo, *diff_args)` (default `["--cached"]`); import `timing_check`; wire its `scan()` into `pre_commit()` (same "skip on auto-sync" bucket as `decisions_problems`) using the staged diff, and into `ci()` using `base..HEAD` when `base` is given (never when `base` is `None` — matches "old code never blocks"); append any `timing-ok` notes to the report text unconditionally. Add `"lib/tests/test_timing_check.py"` to `RULE_FILES`.
3. **`lib/tests/test_timing_check.py`** (new): the 14 tests above, fixture strings built via concatenation to avoid self-matching.
4. **`lib/tests/wait_until.py`** (new): `wait_until(cond, timeout=5.0, interval=0.05) -> bool`, loop-then-final-recheck semantics matching `merge_gate_progress.test.js`'s existing `waitFor`. Add its 3 direct unit tests (inline in the same file or in a tiny `test_wait_until.py` — matching how `decisions_check.py` gets its own `test_decisions_check.py`).
5. **`dashboard/test/support/wait_until.js`** (new): `export async function waitUntil(cond, { timeout = 3000, interval = 20 } = {})`, same semantics. Add its unit test under `dashboard/test/`.
6. **Migrate the four Python duplicates**: delete `wait_for`/`_wait_for` in `test_job_hooks.py`, `test_test_slot.py`, `test_memory_guard.py`, `test_dispatch_fallback.py`; add `from wait_until import wait_until`; update call sites, passing explicit `timeout=`/`interval=` only where the original default differed from the shared default (test_test_slot.py: `timeout=10.0`; test_memory_guard.py: `timeout=10.0`; test_dispatch_fallback.py: `interval=0.01`, and its path-checking `_wait_for(pidfile)` becomes `wait_until(lambda: pidfile.exists() and pidfile.read_text().strip())`). Leave `test_dispatch_fallback.py`'s `_gone()` untouched (different predicate, not one of the ticket's named duplicates).
7. **Migrate the JS duplicate**: delete the local `waitFor` in `merge_gate_progress.test.js`, import `waitUntil` from `./support/wait_until.js`, rename call sites.
8. **`bin/gh`**: add `FAKE_NOW_ENV = "MARVIN_FAKE_NOW"` beside `INSIDE_ENV`/`UI_EVIDENCE_OK`; add a small `_now() -> float` reading that env var (float-parse, fall back to `time.time()` on missing/bad value); replace `now = time.time()` (line 400) with `now = _now()`.
9. **`lib/tests/test_gh_gate.py`**: tests 18–20; rewrite `test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` to inject a fixed `MARVIN_FAKE_NOW` via `env_extra` for all 4 calls.
10. Run the full Python suite (`~/.agents/venv/bin/python -m pytest lib -q`) and the dashboard suite (`npm test` in `dashboard/`) to confirm no regressions from the migration, and confirm `lib/rule_checks.py`'s own `test_the_real_rule_tests_pass_here_and_quickly` stays under its time budget with the new check included.