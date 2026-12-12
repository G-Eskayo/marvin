Now I have the full picture. Here's the plan.

## North-star fit

**Reuses:** the existing `@pytest.mark.macos_only("why")` convention and its enforcement mechanism, defined in `lib/tool_requirements.py` (the `macos_only` marker registered at `lib/tool_requirements.py:76`, enforced by `pytest_runtest_setup` at `lib/tool_requirements.py:86-90`) and registered globally via `pytest_plugins = ["tool_requirements", "outside_state"]` in root `conftest.py:34`. Other test files already follow it correctly, e.g. `lib/tests/test_memory_guard.py:276,302`. No new code, no new abstraction — just applying the existing pattern to the two lines that skipped it.

**Simplest sufficient approach:** this is a one-file, two-line swap of decorator syntax (`@pytest.mark.skipif(sys.platform != "darwin", reason="X")` → `@pytest.mark.macos_only("X")`), carrying the existing reason text forward unchanged. No revert needed — the breaking merge (9d47ccb7 / PR #1597, ticket #1227, "Vitals replaces Activity Monitor and TMOG") is otherwise sound; it just missed this one repo-wide convention (marvin#1117) that `lib/tests/test_tool_requirements.py:208-215` enforces specifically to stop exactly this kind of hand-rolled skip from silently escaping the Mac gate.

**Resource cost:** negligible — a two-line text edit plus running the existing suite; no new tests infrastructure, no runtime cost added.

**Capability:** this doesn't change user-facing capability; it restores main to green so the merge gate (which refuses all PRs while `MAIN_RED`) reopens for every other ticket in the backlog.

## Root cause

CI run [48906591043](https://github.com/G-Eskayo/marvin/actions/runs/48906591043) failed with exactly one test failure (`1 failed, 8477 passed, 116 skipped`):

```
FAILED lib/tests/test_tool_requirements.py::test_mac_only_tests_use_the_one_marker_not_their_own_platform_skips
AssertionError: use @pytest.mark.macos_only('why') instead: ['lib/tests/test_vitals_collector.py']
```

That guard test (`lib/tests/test_tool_requirements.py:208-215`) scans `lib/tests/**/test_*.py` and `bench/tests/**/test_*.py` for hand-rolled `skipif(... sys.platform != "darwin" ...)` patterns, which are banned because they're a second, unaudited way to skip a test on a Mac — the one audited way is `@pytest.mark.macos_only("why")`, which the Mini's merge gate (which runs on macOS) is built to never skip.

The breaking merge is `9d47ccb7` (PR #1597, "Vitals replaces Activity Monitor and TMOG... (#1227)", merged at `64d78fed`), which added `lib/tests/test_vitals_collector.py` with two offending decorators:

- `lib/tests/test_vitals_collector.py:197` — `@pytest.mark.skipif(sys.platform != "darwin", reason="reads env with ps -E on macOS")`
- `lib/tests/test_vitals_collector.py:325` — `@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-specific test")`

(Line 341's `skipif(sys.platform == "darwin", ...)` does **not** match the banned pattern — it skips a test *on* macOS rather than gating a Mac-only test, which is a different, legitimate case. Leave it as is.)

The fix is small, so I'll fix forward, not revert.

## Tests I will write first

Per the ticket's "How we'll try to break it," both items are about verifying the fix on a clean checkout rather than new unit tests, since the existing guard test is already the test that must pass — it's TDD in the sense that it's currently red and I make it green without weakening it:

1. **Confirm the guard test fails exactly as reported, unmodified**, before touching anything — run `lib/tests/test_tool_requirements.py::test_mac_only_tests_use_the_one_marker_not_their_own_platform_skips` and `lib/tests/test_vitals_collector.py` directly in this worktree first, to reproduce locally.
2. **After the fix, the guard test passes with no changes to the test itself** — diff `lib/tests/test_tool_requirements.py` against main to prove I didn't touch its assertion, widen its regex, or add an exclusion/allowlist entry for `test_vitals_collector.py` (that would be "hiding the failure," which the ticket explicitly calls out).
3. **The two originally-failing-named tests still exist, still run, and still pass** on a mac-like environment — `test_reading_the_env_of_a_pid_that_is_gone_returns_nothing` and `test_thermal_returns_none_on_error`, both now gated by `@pytest.mark.macos_only`, not skipped or deleted. Since this worktree may be running on Linux (CI matches that), I'll verify by monkeypatching `_on_mac()`/`sys.platform` the same way existing macos_only tests are exercised elsewhere (e.g., pattern in `lib/tests/test_memory_guard.py`), rather than trusting skip output alone.
4. **Run the full suite on a clean checkout of main, not just the worktree** — per the ticket's explicit break-attempt instruction, after merging run `.github/run-check.sh python` (or equivalent) against a fresh clone/checkout, not just this worktree, to rule out worktree-local state masking the same failure.
5. **No other hidden instances of the banned pattern remain** — re-run the guard test's own regex scan (not just the named test) across `lib/tests/` and `bench/tests/` to confirm `offenders == []` with no exclusions added.

## Decisions

None — this is a mechanical, unambiguous fix with no design choice for the owner to make.

## Task List

1. Reproduce the failure locally: run `lib/tests/test_tool_requirements.py::test_mac_only_tests_use_the_one_marker_not_their_own_platform_skips` and confirm it reports `test_vitals_collector.py` as the sole offender, matching the CI log.
2. Edit `lib/tests/test_vitals_collector.py:197`: replace `@pytest.mark.skipif(sys.platform != "darwin", reason="reads env with ps -E on macOS")` with `@pytest.mark.macos_only("reads env with ps -E on macOS")`.
3. Edit `lib/tests/test_vitals_collector.py:325`: replace `@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-specific test")` with `@pytest.mark.macos_only("macOS-specific test")`.
4. Re-run the guard test and confirm it now passes with `offenders == []`, with the test file (`lib/tests/test_tool_requirements.py`) untouched.
5. Run `lib/tests/test_vitals_collector.py` in full (both on simulated-Mac and simulated-non-Mac conditions, consistent with the test's own existing patching style) to confirm the two now-decorated tests still execute and pass where they're meant to, and skip with the correct `needs macOS: ...` message where they're not.
6. Run the full repo test suite (`.github/run-check.sh python` or the project's documented equivalent) locally to confirm no other regressions, and note the pass count against the CI baseline (`8477 passed` previously, now `8478 passed, 0 failed`).
7. Verify on a clean checkout (not this worktree) per the ticket's break-attempt instructions, to rule out worktree-local state.
8. Open the PR referencing `Closes #1721`, stating the fix is forward (not a revert) and naming the two lines changed, so main goes green and ticket #1721 self-closes on merge.