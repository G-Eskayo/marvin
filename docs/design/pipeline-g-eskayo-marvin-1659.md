Good, no config change needed. Now writing the plan.

## North-star fit

**Reuses:** `lib/rule_checks.py`'s `secret_hits()` pattern (`lib/rule_checks.py:87-101`) and its shared `_added_lines(repo)` helper (`lib/rule_checks.py:72-84`), which already extracts (path, line, text) for every line a diff *adds* — language-agnostic, since it's plain `git diff` text, so it already covers `.py` and `.js`/`.jsx` test files with no new plumbing. The "Rules" check is already wired as a required CI check (`.github/required-checks.json:5-18`, `python lib/rule_checks.py ci`) and as the pre-commit hook (`rule_checks.pre_commit`), so a new category slots in exactly where `secret_hits`/`decisions_problems` already do — no new CI config. For the clock-injection half, `lib/gh_budget.record(state, caller, now, config)` (`lib/gh_budget.py:91`) already takes `now` as a pure parameter; the only real gap is `bin/gh:400`'s `now = time.time()`, which has no test-visible override, and `lib/tests/test_gh_gate.py:336` (`test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute`) makes 4 *real* subprocess calls "rapidly" and relies on them landing in the same wall-clock minute — this is the exact flake class (confirmed live in current `bin/gh`; no `MARVIN_GH_NOW` or equivalent exists yet, verified by grep).

**Simplest sufficient approach:** one regex-based category function (`timing_hits`) added beside `secret_hits`, scanning only added lines in files that look like test files; one small new `wait_until` module reused by both languages' tests; one env-var clock override at the single real production call site (`bin/gh`) that currently can't be injected. No AST parsing, no new lint toolchain, no second CI job.

**Spends:** a few ms per PR (regex over already-collected diff lines, same cost class as `secret_hits`); the only structural addition is `lib/test_support.py` (~15 lines) and `dashboard/test/support/wait_until.js` (~10 lines).

**Phone-OS direction:** neutral — pure CI/test-infrastructure hygiene.

**More capable, not more passive:** yes — it stops main from going red on the *same* timing mistake repeatedly (6 cited incidents since 2026-10-30) without taking away judgment: the `# timing-ok: <reason>` escape hatch keeps a human (or agent) decision visible and explained, rather than silently special-casing anything.

## Files read before this plan

`lib/rule_checks.py`, `lib/tests/test_rule_checks.py`, `lib/gh_budget.py`, `lib/tests/test_gh_budget.py`, `bin/gh` (lines 390-462), `lib/tests/test_gh_gate.py` (lines 334-420), `lib/tests/test_job_hooks.py` (lines 40-80), `lib/real_home_guard.py`, `lib/tests/conftest.py`, `dashboard/vitest.config.js`, `dashboard/test/support/temp_home.js` (listed), `dashboard/test/merge_gate_progress.test.js` (lines 370-394), `.github/required-checks.json`, `CONTEXT.md` (grep).

## Decisions

None needed — the ticket's "What to build" and acceptance criteria fully specify the design; implementation choices below (env-var name, same-line marker) are mechanical, not judgment calls.

## Tests first (one per "How we'll try to break it" item, plus misuse not in that list)

All in `lib/tests/test_rule_checks.py` unless noted; follow the existing `repo`/`_stage` fixtures there.

**Ticket's listed attacks:**
1. `time.sleep(2)` on an added line in a staged test file, followed later by an assert → `pre_commit`/`timing_hits` flags it, message names `test_support.wait_until`.
2. Same file with an *old*, already-committed `time.sleep`, and the new commit only adds an unrelated line → passes (mirrors `test_a_key_already_committed_is_not_flagged_again`).
3. `# timing-ok: <reason>` on the same line as the sleep → not flagged; the reason string appears in the check's returned report text.
4. `from time import sleep as nap` + `nap(2)` added in a test file → flagged (alias case).
5. `asyncio.sleep(2)` added in a test file → flagged.
6. `subprocess.run(["sleep", "2"])` (or `Popen`) added in a test file, used to wait → flagged.
7. A sleep added inside **non-test** production code (e.g. `lib/some_module.py`, not under `tests/`/`test/` and not matching `test_*.py`) → not flagged (false-positive guard named explicitly in the ticket).
8. `setTimeout` wait added in a vitest test file (`await new Promise((r) => setTimeout(r, 50))`) → flagged, message names the JS `waitUntil` helper.
9. `setTimeout` used for a one-shot debounce/abort *inside a non-test source file* (e.g. `dashboard/src/x.js`) → not flagged (mirrors the existing `polling_guard` one-shot exemptions, but here simply because it isn't a test file).
10. Wall-clock boundary logic added directly in a test (`datetime.now().minute`, `time.time() // 60`, JS `new Date().getMinutes()`) without going through an injected clock → flagged.
11. A real shared cache path added directly in a test (`Path.home() / ".claude"`, `"~/.cache"` literal, `os.path.expanduser("~/.cache")`) → flagged, message names `tmp_path` / `real_home_guard.py`.

**Misuse not in the ticket's list:**
12. Empty diff (nothing staged/changed) → no crash, no hits.
13. A huge single-line diff (very long line containing a sleep) → still matched, no pathological regex blowup (keep patterns anchored, no nested quantifiers).
14. Malformed/binary file among the added files (can't be decoded as text) → skipped, not a crash (mirrors `decisions_problems`' `except OSError: continue`).
15. A test file renamed/moved (`--diff-filter=ACMR` already includes R) with a pre-existing sleep untouched → passes (old code, not re-added).
16. Two added lines in the same hunk, one with `# timing-ok:` and one without → only the unmarked one is flagged (marker is same-line, not whole-hunk).
17. `wait_until` itself, called from `lib/test_support.py`, is **not** flagged — `lib/test_support.py` is not a test file by the path convention (doesn't start with `test_`, isn't under `tests/`), so the helper's own internal `time.sleep(interval)` is legitimate and must not trip the Rules check (this is the "sleep inside the code under test, not the test" case applied to the helper itself).
18. For the clock injection (new tests in `lib/tests/test_gh_gate.py`): `MARVIN_GH_NOW` unset → real `time.time()` used; garbage value (`"not-a-number"`) → falls back; empty string → falls back; `"0"` → falls back (zero is falsy, never a real epoch); valid nonzero float → used exactly, logged verbatim in `gh-calls.jsonl`'s `t` field; **the rewritten** `test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` passes a fixed `MARVIN_GH_NOW` to all 4 calls so it can never straddle a real minute boundary again.
19. `lib/tests/test_support.py` (new, for the helper itself): `wait_until` returns `True` as soon as `cond()` is truthy, without waiting the full timeout (checked via elapsed time budget); returns `False` after timeout when `cond()` never becomes truthy; `cond` that raises on early calls and succeeds later is not swallowed/retried (only a falsy return is retried — matches `wait_for`'s existing contract, don't silently broaden it); `timeout=0` returns immediately based on one check, no sleep.
20. Vitest equivalent (`dashboard/test/support/wait_until.test.js`, new): same four cases as above, JS-side (`waitUntil` resolves true as soon as the predicate is true; resolves false after the timeout; a zero timeout checks once; a predicate that throws propagates, it isn't retried).

## Task List

1. Add `lib/test_support.py` with `wait_until(cond, timeout=5.0, interval=0.05) -> bool`, migrated verbatim in behavior from `test_job_hooks.py`'s existing `wait_for` (test #19 first).
2. Update `lib/tests/test_job_hooks.py` to import `test_support` and call `test_support.wait_until`, removing the local `wait_for` def and its call sites.
3. Add `dashboard/test/support/wait_until.js` exporting `waitUntil(cond, { timeout = 3000, interval = 20 } = {})`, and update `dashboard/test/merge_gate_progress.test.js`'s local `waitFor` (line 379) to import and use it (test #20 first).
4. Add `MARVIN_GH_NOW` env-var override in `bin/gh` at the `now = time.time()` call site (~line 400): parse as float, fall back to `time.time()` on missing, empty, unparseable, or falsy-zero values (test #18 first).
5. Rewrite `test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute` in `lib/tests/test_gh_gate.py` to inject a fixed `MARVIN_GH_NOW` across its 4 calls, and add the new clock-injection tests from #18 alongside it.
6. Add `timing_hits(repo)` to `lib/rule_checks.py`: a test-file detector (path matches `test_*.py`, `*_test.py`, `*.test.{js,jsx,mjs}`, `*.spec.*`, or sits under a `tests/`/`test/` directory segment), reusing `_added_lines()`, with regexes for: `time.sleep(`/aliased sleep calls, `asyncio.sleep(`, `subprocess.*sleep` used as a wait, vitest `setTimeout` waits (`new Promise(...setTimeout...)`), wall-clock minute/second access (`datetime.now().minute/.second`, `time.time() // 60`, `new Date().getMinutes/getSeconds()`), and real shared-cache literals (`Path.home()/".cache"`, `Path.home()/".claude"`, `~/.cache`, `~/.claude`, `expanduser(...)`). Each hit's message names the shared helper to use. A same-line `# timing-ok: <reason>` / `// timing-ok: <reason>` marker suppresses the flag and surfaces the reason in the report text instead (tests #1–#17 first).
7. Wire `timing_hits` into `rule_checks.pre_commit()` (skipped for `MARVIN_COMMIT_KIND=auto-sync`, same as `decisions_problems`) and into `rule_checks.ci()` (always runs, same as the rule tests), with messages prefixed `timing:` to match the existing `secret:`/`decisions:` prefix convention.
8. Run the full `lib/tests/test_rule_checks.py`, `lib/tests/test_gh_gate.py`, `lib/tests/test_gh_budget.py`, `lib/tests/test_job_hooks.py` suites and the new `dashboard/test/support/wait_until.test.js` / updated `merge_gate_progress.test.js` under vitest, to confirm nothing else in the existing suites now trips the new `timing_hits` check against its own historical diff (it only looks at added lines going forward, so this should be a no-op on history, but verify against a representative recent PR diff).