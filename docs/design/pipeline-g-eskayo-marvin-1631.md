Good, no concurrent churn risk. Here's the plan.

## North-star fit

Reuses two existing patterns rather than inventing anything:
- **Hermetic env isolation**: `lib/tests/test_helper_tab.py:229,287` already do `monkeypatch.delenv("WEZTERM_PANE", raising=False)` in sibling `run_helper` tests for exactly this reason (ambient terminal state must not change test behavior). The two broken tests just never got the same treatment.
- **Scoped env capture**: `lib/build_type_measure.py:231` already names the exact keys worth watching (`_SELECTION_ENV = ("MARVIN_BASE", "MARVIN_SELECTED_TESTS")`); its test fixture just didn't use that tuple when capturing.

Simplest sufficient approach: no production code changes (the WezTerm tab-rename itself is correct behavior — `lib/helper_tab.py:120-126`); only the tests are non-hermetic and over-broad in what they capture/assert. Fixing capture-time scope (store only the handful of named keys, never a full `os.environ` copy) is strictly cheaper than any assertion-level redaction scheme, and it structurally prevents the GH_TOKEN-dump failure mode rather than just hiding it in one spot. Saves future CI/log tokens and risk (no secret can ever reach a pytest failure message from these sites again), spends a small one-time diff. Leaves the test suite more trustworthy (a red run is real), which is what north star 2 asks for — not about user passivity, this is pure test hygiene.

## Audit of the rest of the suite (ticket's "check the rest" bullet)

Grepped every `*.append(...env...)`-shaped capture across `lib/tests/`. Found the exact "whole-env-dict-in-an-assert" shape in two more places beyond the ticket's named tests:

| File | Capture | Risky assert(s) |
|---|---|---|
| `lib/tests/test_helper_tab.py:322-326` (`test_run_helper_strips_claude_env_vars_by_default`) | `seen_env.append(k['env'].copy())` — full `os.environ` | `"CLAUDE_CODE_FOO" not in seen_env[0]` etc. (lines 336-338) |
| `lib/tests/test_build_type_measure.py:386` (`_fake_pytest`) | `"env": dict(env)` — full `os.environ` minus `_SELECTION_ENV` | `"MARVIN_SELECTED_TESTS" not in base[0]["env"]` (447), `"MARVIN_BASE"/"MARVIN_SELECTED_TESTS" not in r["env"]` (519-520) |
| `lib/tests/test_wezterm_cli.py:116` (`Rec.__call__`) | `self.envs.append(k.get("env") or {})` — full `os.environ` minus one key, built by `wezterm_cli.py:144` | `"WEZTERM_UNIX_SOCKET" not in r.envs[0]` (143) |

Checked and judged **not** the same pattern (kept as-is):
- `test_run_helper_keeps_claude_env_vars_when_flag_set` (same file, lines 342-363) — already only uses `.get(key)`, never `in`/`not in` on the dict itself. Safe already.
- `test_credit_on_plan_limit.py` (`_on_credit` helper) and `test_pr_ticket_check.py` (`_captured_env`) — both do capture full envs, but every assertion goes through a `.get(key)` call or a helper predicate function, never a literal `"key" not in <full_dict>`/`== <full_dict>` inside the test's own `assert` statement, so pytest's assertion-rewrite can't surface the full dict in a failure message.
- `test_project_profile.py:136,349` — already extract a single named value (`env.get("DEVELOPER_DIR")`, `env.get("GH_TOKEN")`) at capture time, never store the whole dict.

## Tests to write/fix first

This ticket's deliverable *is* the test fix, so "tests first" means landing the corrected assertions and proving they still catch regressions:

1. `test_run_helper_strips_claude_env_vars_by_default` / `test_run_helper_keeps_claude_env_vars_when_flag_set` (ticket's named cases) — made hermetic (pass identically whether `WEZTERM_PANE`/`WEZTERM_UNIX_SOCKET` are set or not) and non-leaking.
2. Case the ticket's evidence covers but didn't separately list: same two tests run **with `WEZTERM_PANE` set to a fake pane id** (simulating the WezTerm-tab misuse case directly, not just absence) — verify by temporarily setting `WEZTERM_PANE=99` locally while iterating, confirming count stays 1; not kept as a committed parametrization since it would require a live/fake WezTerm socket and the existing sibling tests (`test_the_helpers_exit_...`, lines 223-234, 281-291) already establish the del-env convention is sufficient — adding a third copy would be a needless abstraction for two call sites that already share the convention by precedent.
3. `test_build_type_measure.py` 3 sites (447, 519, 520) — same misuse: a real run-the-suite call that also sets `MARVIN_BASE`/`MARVIN_SELECTED_TESTS` in the test's own ambient env (already exercised by `monkeypatch.setenv` in `test_paired_ignores_marvin_base_and_a_selection_already_in_the_environment`, line 511-512) must still assert without being able to dump the rest of `os.environ`.
4. `test_wezterm_cli.py:143` — `test_without_a_socket_the_inherited_one_is_dropped_so_nothing_is_aimed_by_accident` must keep catching a regression (socket not actually dropped) without a dump path.
5. Misuse the ticket's "Done when" didn't spell out, added per the adversarial-TDD rule: a **malformed/huge** case — confirm the new scoped-capture helpers degrade safely when `env=None` is passed (some callers pass no `env` kwarg at all) — already handled by the existing `if 'env' in k` / `k.get("env") or {}` guards, kept as-is, just verified it still holds after the edit.
6. Recurrence check named in the ticket: `pytest lib/tests/test_helper_tab.py` green when run from inside an actual WezTerm tab on the Mini (manual verification step, not an automated test — can't fake a real terminal in CI).

No Decisions section needed — the ticket is unambiguous about the two required outcomes (hermetic tests, no-leak assertions), and the "clear env vars" vs "record only the helper's own command" choice is an implementation detail with an existing precedent in the same file, not a judgment call for the owner.

## Task List

1. `lib/tests/test_helper_tab.py`: in both `test_run_helper_strips_claude_env_vars_by_default` and `test_run_helper_keeps_claude_env_vars_when_flag_set`, add `monkeypatch.delenv("WEZTERM_PANE", raising=False)` and `monkeypatch.delenv("WEZTERM_UNIX_SOCKET", raising=False)` (reusing the convention from lines 229/287).
2. Same file: change `capture_env` in both tests to append only the four watched keys (`CLAUDE_CODE_FOO`, `CLAUDECODE`, `CLAUDE_EFFORT`, `NORMAL_VAR`) instead of `k['env'].copy()`.
3. Same file: change the `"KEY" not in seen_env[0]` assertions (lines 336-338) to `seen_env[0]["KEY"] is None`, matching the `.get()` style already used in the second test.
4. `lib/tests/test_build_type_measure.py`: in `_fake_pytest`'s `fake()`, capture `"env": {k: env.get(k) for k in btm._SELECTION_ENV}` instead of `dict(env)`.
5. Same file: update the three affected assertions (447, 519, 520) from `"KEY" not in r["env"]` to `r["env"]["KEY"] is None`.
6. `lib/tests/test_wezterm_cli.py`: in `Rec.__call__`, capture only `{"WEZTERM_UNIX_SOCKET": (k.get("env") or {}).get("WEZTERM_UNIX_SOCKET")}` instead of the whole env dict.
7. Same file: update line 143's assertion from `"WEZTERM_UNIX_SOCKET" not in r.envs[0]` to `r.envs[0]["WEZTERM_UNIX_SOCKET"] is None`.
8. Run `pytest lib/tests/test_helper_tab.py lib/tests/test_build_type_measure.py lib/tests/test_wezterm_cli.py -v` from inside this WezTerm tab (the actual repro environment) to confirm all green, then run the full `lib` suite once to check for any other regressions before opening the PR.