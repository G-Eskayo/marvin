## North-star fit

**Reuses, before adding anything:**
- `lib/wezterm_cli.py`'s `Wezterm` wrapper (marvin#1059, closed) — the one place every `wezterm cli` call goes through. I extend it with a `split_pane` method following the exact shape of its existing `spawn` (same `_ok`/pane-id-parsing pattern) rather than shelling out to `wezterm cli split-pane` from anywhere else.
- `lib/session_work.py`'s chat record (`cwd` field, already populated at `SessionStart`) and its `env.get("WEZTERM_PANE")`/`WEZTERM_UNIX_SOCKET` pattern — the same way `env_chat_key` identifies "which pane is this hook running in." No new chat-tracking store.
- `.github/required-checks.json` + `lib/required_checks.py` (marvin#826) — already the one place that lists "this repo's tests," read identically by CI and the merge gate. The tests-split reuses `required_checks.load()` instead of inventing a second definition of "the repo's suite," and `.github/run-check.sh <id>` (present, verbatim, in every onboarded repo) to actually run each one.
- `lib/chat_helpers.py`'s already-wired `SubagentStart` hook (`marvin_hooks.py:100`, 5 s budget, standard-library-only, never blocks) — the helper-progress split is added *inside* that existing handler, not a new hook registration.
- WezTerm's own native default (`SplitPane` with no explicit `cwd` uses the source pane's current working directory) for the plain shell split — no Python needed for that half at all.
- The `💬`/`🔧`/`✅` rendering convention already shipped at `~/.agents/logs/helper-live.py` (marvin#939's interim fix) — the new progress renderer matches it visually but is its own small pure function (see below for why it isn't literally imported).

**Why this is the simplest sufficient approach:** two of the three asks need no new runtime logic at all (native WezTerm split + existing required-checks data). Only the "run the suite" filter and the "tail a growing transcript safely" logic are new, and both are small, pure, easily-tested functions, not frameworks.

**Where it spends/saves:** zero new background processes/polling loops when idle — splits only exist while someone presses a key or a helper is actually running, and they're normal child panes WezTerm already manages (no new daemon, no new state file).

**User capability:** leaves Gil more capable — he checks a diff, runs tests, or watches a helper without alt-tabbing or breaking flow, and nothing here does work *for* him that he'd otherwise have done by hand (it just removes tab-switching friction).

---

## Tests to write first

From "How we'll try to break it," plus misuse it didn't name:

1. **No worktree / not a git repo** — pane's cwd isn't inside any git checkout → tests-split script prints a clear one-line message and drops to an interactive shell; does not crash, does not hang.
2. **Repo has no `.github/required-checks.json`** (onboarded-but-bare, or a plain non-MARVIN clone) → clear "nothing to run" message, exit 0, shell still opens.
3. **Repo has required checks but none are real test suites** (e.g. only `rules`/`secret-scan`, both `parser: exit-code`) → script says so rather than silently running nothing with no explanation, or silently running a lint check mislabeled as "tests."
4. **Tests that never end** — the spawned test command hangs. The split pane running it must never block or delay anything in the chat's own pane (separate process/pane by construction — test asserts the test command is `Popen`'d into its own WezTerm pane, not run inline in the hook or a blocking call in the key-binding path).
5. **The helper already finished** before its progress view is opened (fast subagent, or a race where the split spawns late) — the tailer reads the whole transcript, renders the terminal `"result"` line, and **stops following** instead of blocking forever on a `tail -f`-style wait that will never see more data.
6. **The helper's transcript file doesn't exist yet** — `SubagentStart` can fire before Claude Code has created `agent-<id>.jsonl`. The tailer must poll briefly and bounded, then give a clear message if it never appears, never hang indefinitely.
7. **Malformed/empty lines in the transcript** (partial write caught mid-flush, non-JSON line, a line that's valid JSON but not a dict, a content block missing `"text"`/`"input"`) → skipped, never a crash, never a blank render.
8. **`split_pane` on a WeztTerm wrapper**, mirroring the existing `spawn` test suite exactly: returns the new pane id on success; a non-digit/empty response is a clear `WeztermError`; a non-zero return code is a clear `WeztermError`; every call carries the GUI's socket and the call's time limit (hung call errors within it, never hangs the hook).
9. **The hook itself fails or WezTerm is slow/absent** when a helper starts — `chat_helpers.py`'s `start` handling must still record the job doc and return normally (the split attempt is wrapped in its own best-effort try/except, same convention as every other best-effort call already in that function — `_nudge_quietly`, `_installed_claude`), and must fit inside the existing hard `ALARM_S` cap, so the `wezterm_cli` call inside it needs an explicit short timeout, not the 15 s default.
10. **No WezTerm GUI pane at all** (the session isn't in WezTerm — `WEZTERM_PANE` unset, e.g. a bare terminal or CI running the hook) → no split attempted, no error surfaced, nothing printed (same contract `chat_helpers.py` already holds for every hook kind).
11. **Two helpers start concurrently from the same chat** → each gets its own split attempt independently; one failing (e.g. WezTerm briefly busy) must not affect the other.
12. **Repeated empty/huge input**: an empty command list, or a repo whose required-checks list is huge — the filter and runner must handle 0 and N checks without special-casing either.
13. **Wrong permissions / stale state**: the transcript path exists but isn't readable, or disappears mid-tail (file deleted while following) → caught, ends the follow cleanly, no crash.

---

## Decisions
<!-- marvin:decisions -->
### keys: Which keys open the shell split and the tests split?
- [ ] A: `CMD+SHIFT+Enter` (shell) / `CMD+SHIFT+T` (tests)
- [ ] B: `CMD+ALT+S` (shell) / `CMD+ALT+R` (run tests)
- [ ] C: a leader key (`CTRL+A`, then `s` / `t`), tmux-style — first leader binding in MARVIN's WezTerm config, future MARVIN actions (#1058 story 37's command palette) could stack on the same leader

### helper-split-trigger: When does a helper's progress split open?
- [ ] A: Automatically, every time any helper (Agent-tool subagent) starts — matches the Activity tab's existing granularity (every tracked helper), but could pop many panes in a session that runs several helpers
- [ ] B: Automatically, only for a helper started in the foreground (not `run_in_background`) — fewer, more relevant splits, needs the Agent tool's call to be distinguishable in the hook payload (to confirm during implementation)
- [ ] C: Manual — a key opens a split showing the most recently started (or still-running) helper's progress, nothing pops on its own
<!-- /marvin:decisions -->

---

## Task List

1. **`lib/wezterm_cli.py`**: add `Wezterm.split_pane(pane: int, program: list[str], cwd: Path | None = None, direction: str = "right", percent: int | None = None) -> int`, mirroring `spawn`'s `_ok` + pane-id-parsing pattern exactly. Confirm exact `wezterm cli split-pane` flag names against the installed binary's `--help` while implementing.
2. **`lib/tests/test_wezterm_cli.py`**: add `split_pane` tests mirroring the existing `spawn` tests (returns new pane id; malformed/non-digit output is a `WeztermError`; failing call is a `WeztermError`; socket/timeout threaded through correctly).
3. **`lib/chat_tests_split.py`** (new): given the process's own cwd, find the git repo root; load `.github/required-checks.json` via `required_checks.load`; filter to `where == "both"` checks whose `parser` is a real test parser (`pytest`, `vitest`, `swift-test`, `xcodebuild` — not `exit-code`); run each via `.github/run-check.sh <id>` with output streamed live to the pane; print a one-line pass/fail summary per check; handle "not a git repo," "no required-checks.json," and "no test-shaped checks" with clear one-line messages; end by handing the pane to an interactive shell (same convention as `helper_tab.wrapper_script`'s `exec zsh -l`).
4. **`lib/tests/test_chat_tests_split.py`** (new): cover tests 1–4 and 12 above as pure-function tests (the filter and the repo-root lookup), with a fake runner standing in for `.github/run-check.sh`.
5. **`lib/helper_progress_tail.py`** (new): `render_line(raw: str) -> str | None` (pure, mirrors the `💬`/`🔧`/`✅` convention); a bounded-poll `follow(path, status_fn)` generator that waits for the transcript file to appear, yields rendered lines as the file grows, and stops once a `"result"` line renders or `status_fn()` says the run is no longer `"running"`; a small CLI entry point that calls it against a transcript path + the helper's own job-doc path, then execs an interactive shell.
6. **`lib/tests/test_helper_progress_tail.py`** (new): cover tests 5–7 and 13 above — file doesn't exist yet, already-finished transcript doesn't hang, malformed lines skipped, deleted file ends cleanly.
7. **`lib/chat_helpers.py`**: in `handle()`'s `"start"` branch, after recording the job doc, add a best-effort `_open_progress_split(aid, transcript_path, env)` (per the decision above) that reads `WEZTERM_PANE`/`WEZTERM_UNIX_SOCKET` from `env` and calls `wezterm_cli.Wezterm(...).split_pane(...)` with an explicit short timeout, wrapped exactly like the function's existing best-effort calls (never raises, never prints, fits inside `ALARM_S`).
8. **`lib/tests/test_chat_helpers.py`**: add tests 9–11 above (hook still records the job doc when the split call raises/errors; no attempt when `WEZTERM_PANE` is absent; two concurrent `start` events don't interfere with each other), injecting a fake splitter.
9. **`config/wezterm/marvin.lua`**: add `config.keys` with the two bindings chosen in Decision `keys` — shell split via native `wezterm.action.SplitPane` (no `cwd`, defaults to the pane's own), tests split via `SplitPane` with a `command` running `lib/chat_tests_split.py` through the venv's Python.
10. **CONTEXT.md**: a short addition near the existing "Chat tab" entry recording these two mechanisms as built (marvin#1077), so a later ticket can find and reuse them instead of re-deriving.
11. Run the full repo suite (`python-tests` + `dashboard-tests`, since this change touches both `lib/` and `config/wezterm/`) before considering it done, per the standing "full suites before a hand-merge" rule.