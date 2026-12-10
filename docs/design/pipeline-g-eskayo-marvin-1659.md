## North-star fit

**Reuses before adding anything new:**
- `lib/rule_checks.py`'s existing diff machinery (`_added_lines`, `secret_hits`, `decisions_problems`, `pre_commit`, `ci`) — the new timing rule slots into the same "Rules" CI check and pre-commit hook, not a new gate.
- `lib/decisions_check.py` as the structural template for a new sibling `lib/timing_check.py` (a pure checker module `rule_checks.py` imports and calls), mirroring exactly how `decisions_problems()` wraps `decisions_check.refusal()`.
- `lib/tests/test_rule_checks.py`'s `repo`/`_stage`/`_git` real-git-repo fixtures, reused unchanged for the new integration tests (same file already tests secrets + decisions this way).
- The four existing duplicated pollers — `lib/tests/test_job_hooks.py:66 wait_for`, `lib/tests/test_memory_guard.py:293 _wait_for`, `lib/tests/test_dispatch_fallback.py:420 _wait_for`, `lib/tests/test_test_slot.py:44 _wait_for` — are the extraction source for the one shared Python helper, not a new design.
- `dashboard/test/support/temp_home.js` + `assert_temp_home.js` as the structural template for the new `dashboard/test/support/wait_until.js` (same directory, same plain-ES-module style).
- `bin/gh`'s existing test-only env-knob pattern (`GH_GATE_NO_BUDGET`, `MARVIN_PULL_ONLY`) for the injectable clock — already the exact seam **PR #1665** (open, green, fixing #1652) adds at `bin/gh:398` (`MARVIN_GH_NOW`). Nothing new is designed here; see Decision 1.
- `lib/gh_budget.py`'s `record(state, caller, now, config)` is **already** pure/injectable — confirmed by reading it; no change needed there, only at `bin/gh`'s one `time.time()` capture point.

**Simplest sufficient approach:** one small pure-function module (`lib/timing_check.py`) using only `ast` + `re` (stdlib, no new dependency, matching `decisions_check.py`'s "stdlib only" constraint since this also runs on every commit); one small JS module with no new npm dependency. Python sleep/asyncio-sleep detection uses `ast` (not regex) specifically so it can tell a *fixed* wait (`time.sleep(2)` as a bare statement) from a *polling* wait (`time.sleep(0.05)` inside a `while`/`for` body — the exact shape `wait_until` itself uses), which a regex can't distinguish and which is the main source of false positives against the ticket's own new helper and the four existing loops it's absorbing.

**Token/resource cost:** negligible and one-time. AST-parsing only the test files a commit/PR actually touches (already filtered to added lines) costs low milliseconds; no new runtime dependency on either side. This spends a little CI/pre-commit time to save much more: every example in the ticket's Purpose section (#1003, #1144, #1495, #992, #1156, #1652) was a real send-back or a red main that cost a Mini test run plus an agent round-trip.

**Phone-OS direction (north star 2):** not applicable — this is build-pipeline tooling, not something the phone-OS vision measures.

**User capability (north star 3):** makes Gil more able, not more passive — it removes a recurring *mechanical* failure class (flaky timing, shared-cache pollution) at the point of writing, before it ever reaches the Mini or GitHub, without touching any judgment call that should stay his.

**North star 4 (best tool for making tools):** this is squarely that — a rule that prevents one whole category of future tickets like this one from recurring, exactly the "compounding leverage" principle.

---

## Decisions

<!-- marvin:decisions -->
### gh_budget_now_seam: PR #1665 already adds the exact `MARVIN_GH_NOW` injectable-clock seam this ticket's 4th acceptance criterion asks for (open, all checks green, fixing #1652). How should this ticket handle it?
- [ ] A: Wait for #1665 to merge first; this PR then only verifies the criterion is met and adds the rollover-through-subprocess test its own review flagged as missing, no duplicate seam
- [ ] B: Implement the same seam directly in this PR now (don't wait), folding in the three non-blocking code-review notes already posted on #1665 (`math.isfinite` guard on `MARVIN_GH_NOW`, a logged warning if the var leaks outside a test process, the missing end-to-end minute-rollover test, and tightening the lenient `before <= t <= after or abs(...) < 60` assertion to the strict form) — accepting a likely merge conflict with #1665 whichever lands second

---

## Tests to write FIRST

**A. `lib/wait_until.py` (new) — `lib/tests/test_wait_until.py` (new)**
1. Returns `True` as soon as `cond()` turns true, well before `timeout` elapses (asserts elapsed ≪ timeout — proves it polls, doesn't sleep the full window).
2. Returns `False` (never raises) when `cond()` never turns true within `timeout`.
3. `interval` controls poll frequency: a counting `cond()` is called roughly `timeout/interval` times, not once and not thousands of times (misuse: a caller passing a near-zero interval must not busy-spin unboundedly — bound the minimum interval).
4. `cond()` that raises propagates immediately instead of being swallowed and retried forever (a bug in the condition must surface, not hide behind "still waiting").
5. `timeout=0` and a negative `timeout` each check `cond()` exactly once and return promptly — never sleep, never hang (bad/malformed input).
6. Two independent concurrent calls to `wait_until` (different threads, different conditions) don't share state or interfere (misuse: concurrency) — the function holds no module-level mutable state.
7. A `cond()` already true on the very first check returns immediately even when `timeout` is huge (no double-counting of start time).

**B. `lib/timing_check.py` (new, pure detection functions) — `lib/tests/test_timing_check.py` (new)**
8. `time.sleep(2)` as a bare statement (not inside `while`/`for`) in a test file's added lines → flagged, message names `wait_until`.
9. The identical `time.sleep(0.05)` call, but written inside a `while`/`for` loop body (the `wait_until`-shape) → not flagged (this is the exemption that protects the new helper's own implementation and the four migrated pollers).
10. `from time import sleep as nap` + an added bare `nap(2)` call → flagged (aliased-import misuse case from the ticket).
11. `asyncio.sleep(2)` as a bare statement in an `async def test_...` → flagged.
12. A `time.sleep(n)` call where `n` is a variable, not a literal → not flagged by this rule (a configurable backoff isn't the "fixed wait" pattern; avoids a plausible false positive not in the ticket's list but reachable by it).
13. `setTimeout(fn, 500)` as an added line in a `*.test.js`/`*.test.jsx` file → flagged, message names the new `waitUntil` helper.
14. A literal `~/.cache` or `~/.claude` path string added in a test file (e.g. `Path.home() / ".cache" / "chroma"`, `os.path.expanduser("~/.claude")`) → flagged.
15. `int(time.time() // 60)` or `datetime.now().minute` added in a test file (no injected clock) → flagged.
16. The legitimate injected-clock shape already used in `lib/tests/test_gh_budget.py` — a module-level `NOW = 1_800_000_000.0` constant passed explicitly, `time.time()` never called — is **not** flagged (false-positive guard, since this is exactly the pattern the ticket wants kept).
17. The identical `time.sleep(2)` bare statement added in a **non**-test file (e.g. `lib/some_module.py`) → not flagged (the ticket's explicit false-positive case: "a sleep inside the code under test... must not trip it").
18. `# timing-ok: it's testing a real 2s debounce, not a condition` on the flagged line → not refused, and that reason string is present in the check's returned report text.
19. A test file with a Python syntax error among its added lines → the check reports it couldn't parse that file and does not crash the whole Rules check (fails open per-file, same posture as `decisions_check`).
20. A single added file of several thousand lines (pathological size) → completes without hanging (bounded, not quadratic in practice).
21. A path listed in the diff that no longer exists at the content being read (deleted/renamed file) → skipped, no `OSError` crash (mirrors `decisions_problems`'s existing deleted-doc handling).

**C. `lib/rule_checks.py` wiring — appended to `lib/tests/test_rule_checks.py`, reusing its `repo`/`_stage` fixtures**
22. A PR that touches only an unrelated line in a file that already has an old, untouched `time.sleep(2)` → passes (the diff-scoping acceptance criterion, same shape as the existing `test_a_key_already_committed_is_not_flagged_again`).
23. `ci()` with `$MARVIN_BASE` set flags only the lines actually added in `base..HEAD`, not lines from earlier history (mirrors `test_ci_checks_the_docs_the_branch_changed_since_its_base`).
24. `ci()` with no base (whole-repo scan) still exempts the loop-shaped sleeps already in the four existing `_wait_for`/`wait_for` test helpers once they're migrated (regression guard: migrating them must not make the Rules check immediately fail on itself).
25. `pre_commit()` with `MARVIN_COMMIT_KIND=auto-sync` skips the timing check (it judges new test *work*, like the decisions check, not a sync commit) — mirrors `test_an_auto_sync_commit_skips_the_slow_rules_but_never_the_secret_scan`.
26. Running `ci()`/`pre_commit()` twice back-to-back on the same staged/committed state is idempotent (no state mutated across calls; misuse: repeats).
27. Calling `pre_commit()` from two threads against independent temp repos concurrently doesn't crash or cross-contaminate results (misuse: concurrency, same spirit as existing gh_budget concurrency test).
28. A staged file that is unreadable (bad permissions) is skipped, not crashed on (misuse: wrong permissions, mirrors `decisions_problems`'s `OSError` handling).
29. `lib/timing_check.py` is added to `RULE_FILES` and its own tests are picked up by `run_rule_tests(full=True)` (mirrors `test_the_rule_tests_are_the_content_rules_and_exist`).

**D. gh_budget/`bin/gh` injectable clock (scope depends on Decision 1)**
30. `MARVIN_GH_NOW="nan"`/`"inf"`/`"-inf"` falls back to `time.time()` instead of crashing downstream `int(now // 60)` math (closes #1665's first review note; use `math.isfinite(v) and v > 0`).
31. `MARVIN_GH_NOW` set outside a test process (no `PYTEST_CURRENT_TEST`) logs a warning entry instead of silently freezing every caller's minute bucket forever (closes #1665's second review note).
32. Two `_run()` calls through the real `bin/gh` subprocess with `MARVIN_GH_NOW` values 61 s apart roll the per-caller counter over correctly end-to-end, not just at the pure-function level (closes #1665's third review note — the gap it flagged in its own tests).
33. The existing `test_injectable_clock_unset_uses_wall_clock`-style assertion is tightened to `before <= logged_t <= after` only, dropping the lenient `or abs(...) < 60` fallback (closes #1665's fourth review note).
34. `lib/tests/test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` (the originally flaky test) now passes 50/50 in a tight repeat loop with the fixed clock, where it previously had a nonzero real-time-dependent failure rate.

---

## Task List

1. Add `lib/wait_until.py`: `wait_until(cond, timeout=5.0, interval=0.05) -> bool`, pure, no module state. Write `lib/tests/test_wait_until.py` first (tests 1–7).
2. Add `lib/timing_check.py`: AST-based Python sleep/asyncio-sleep detection (bare-statement vs. in-loop, alias resolution), regex-based JS `setTimeout` detection, regex-based `~/.cache`/`~/.claude` literal detection, regex-based wall-clock minute/second-bucket detection, and `# timing-ok:`/`// timing-ok:` marker handling — all scoped to test-file paths only (`test_*.py`/`*_test.py`, `*.test.js`/`*.test.jsx`). Write `lib/tests/test_timing_check.py` first (tests 8–21).
3. Generalize `lib/rule_checks.py::_added_lines` to accept either `--cached` (pre-commit) or an explicit `base HEAD` range (CI), reusing its existing diff-parsing loop. Add `timing_hits(repo, added_lines, read_file=...)` calling into `lib/timing_check.py`, and a whole-file-scan fallback for CI's no-base case (mirrors `decisions_problems`'s existing fallback).
4. Wire `timing_hits` into `pre_commit()` (skipped under `MARVIN_COMMIT_KIND=auto-sync`, like decisions) and into `ci()`. Add `"lib/tests/test_timing_check.py"` to `RULE_FILES`. Write the integration tests first (tests 22–29) against `lib/tests/test_rule_checks.py`'s existing `repo` fixture.
5. Add `dashboard/test/support/wait_until.js`: `export async function waitUntil(cond, { timeout = 5000, interval = 50 } = {})`, same style as `temp_home.js`. Add `dashboard/test/support/wait_until.test.js` covering the vitest-side equivalents of tests 1–4.
6. Migrate the four existing pollers to the shared helper, updating call sites where the signature differs (bool-returning, so three bare `_wait_for(...)` calls in `lib/tests/test_memory_guard.py` become `assert wait_until(...)`):
   - `lib/tests/test_job_hooks.py` (`wait_for` → import `wait_until`)
   - `lib/tests/test_memory_guard.py` (`_wait_for` → `wait_until`, 3 call sites get an explicit `assert`)
   - `lib/tests/test_dispatch_fallback.py` (`_wait_for(path, seconds)` → `wait_until(lambda: path.exists() and path.read_text().strip(), timeout=seconds)`; also rebuild `_gone` on `wait_until`)
   - `lib/tests/test_test_slot.py` (`_wait_for` → `wait_until`)
7. Resolve Decision 1 per the owner's answer:
   - If **A**: confirm #1665 is merged, then add only test 32 (the rollover-through-subprocess gap it left) plus test 34's repeat-loop confirmation.
   - If **B**: implement the `MARVIN_GH_NOW` seam in `bin/gh` directly, folding in tests 30–34, and flag the likely conflict with #1665 in the PR description.
8. Run the full Python suite and the dashboard vitest suite once, locally, honoring "never run the suite under `nice`" and "full suites before a hand-merge" — confirm zero flakes on a tight repeat of the previously-flaky gh_budget test and that the Rules check itself still passes on its own changed files.
9. Open the PR naming this ticket ("Closes #1659"), carrying the Decision above, and listing which existing per-file waiters were removed in favor of `wait_until`.