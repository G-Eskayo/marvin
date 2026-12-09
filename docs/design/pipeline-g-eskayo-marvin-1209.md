## North-star fit

**Reuses:** the exact env-stripping predicate already duplicated in `skills/route/scripts/route.py:227-228,310-312`, `bench/bench.py` (×3), `bench/aesthetics_ab.py:196` — `k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT")`. That idiom (not a shared function — the codebase repeats it inline at each choke point rather than centralizing it) is the pattern to copy verbatim into `lib/helper_tab.py`'s one choke point, `run_helper()` (where `env = {**os.environ, ...}` is built, `lib/helper_tab.py:92-95`). No new file, no new abstraction — this is north star 4's "best tool for making tools" working by extending an existing idiom to a sixth site, not inventing a seventh pattern.

**Why simplest sufficient:** the ticket asks for one choke point; `run_helper()` already is one — every command helper-tab runs, whether opened via `launch()` locally, over SSH to the Mini, or re-queued by `memory_guard`, ends up executing inside this single function. Fixing it there (plus threading one boolean through `launch` → `wrapper_script` → the internal `_run` argv → `memory_ok`'s requeue argv) covers every caller without touching the SSH path, the memory-guard queue, or WezTerm at all.

**Cost:** near-zero — a dict comprehension per launch, one new boolean flag threaded through four existing function signatures. No new dependency, no new process.

**Correction to the ticket's "What to build":** its second bullet (remove the stopgap loop from `~/.agents/logs/laptop-tix/run-resume.sh`) targets a path outside this repo — `git ls-files -- logs/` is empty; `logs/` isn't tracked. That edit can't land in this PR's diff; it's a direct on-disk edit to apply after merge, not part of the plan's task list below.

**Addition beyond the ticket's literal list:** the ticket names `CLAUDE_CODE_*` and `CLAUDECODE` only; the established sitewide idiom also strips `CLAUDE_EFFORT` (confirmed in `bench/RESULTS.md:258`: "matching `run_once()`'s existing isolation"). I'm including it for consistency with every other site that does this stripping — it's the same class of inherited-session leak, not a new design choice, so no owner decision needed.

**User impact:** more capable, not more passive — a crashed session resumed in a helper tab now actually saves a transcript instead of silently losing the work, which is the whole point of a tab Gil can come back to or hand off.

**Decisions:** none. Every choice here either matches the ticket's explicit spec or an established, already-merged codebase idiom; nothing is ambiguous enough to need a button.

## Tests to write first

In `lib/tests/test_helper_tab.py`, using the existing `_run_wrapper`/`_fake_env` fixtures and `pytest.mark.requires_tool("zsh")` pattern already in the file:

1. **AC1** — `run_helper` with `CLAUDE_CODE_CHILD_SESSION`, `CLAUDE_CODE_SESSION_ID`, `CLAUDE_CODE_BRIDGE_SESSION_ID`, `CLAUDE_CODE_MESSAGING_TOKEN`, `CLAUDECODE` set in the env the command sees via `_run_wrapper(..., ["sh", "-c", "env"])`: none of those names appear in stdout.
2. **AC2** — same, but the wrapper built with `keep_claude_env=True` (threaded through `ht.wrapper_script(..., keep_claude_env=True)`): all of them appear in stdout, unchanged values.
3. **AC3** — same stripped run: `PATH`, `HOME`, and a stand-in GitHub credential var (`GH_TOKEN`) are present and unchanged in stdout.
4. **Lookalike names aren't over-matched** — `CLAUDE_CODE` (no trailing underscore) and `MY_CLAUDE_CODE_FOO` survive stripping; only exact-prefix/exact-name matches are removed.
5. **`CLAUDE_CODE_OAUTH_TOKEN` is stripped** by the same blanket rule (closes the narrower case `dispatch_concurrency.py:283` only handles for its own caller).
6. **`CLAUDE_EFFORT` is stripped** too, matching the sitewide idiom.
7. **Break-it B2** — explicit wins: command is `["env", "CLAUDE_CODE_CHILD_SESSION=explicit", "sh", "-c", "echo $CLAUDE_CODE_CHILD_SESSION"]` with the ambient env's `CLAUDE_CODE_CHILD_SESSION` set to something else (or absent): stdout is `explicit`.
8. **Memory-pressure requeue carries the flag** — extend `test_launch_under_memory_pressure_opens_no_tab_and_queues_the_same_launch`'s scenario: call `ht.launch(..., keep_claude_env=True)` and assert the queued argv passed to `memory_guard.guard` includes `--keep-claude-env`.
9. **End-to-end flag plumbing** — `ht.main(["--keep-claude-env", "--group", "G", "--title", "w", "--", "true"])` with `launch` monkeypatched to capture its `keep_claude_env` kwarg: confirm it's `True`, and that omitting the flag gives `False` (regression guard for the 4 signatures that now carry the new parameter).
10. **Empty/no-op case** — an env with no `CLAUDE_CODE_*`/`CLAUDECODE`/`CLAUDE_EFFORT` vars at all: stripping is a no-op, command still runs and succeeds (existing passing tests like `test_success_retitles_done_and_logs_a_passed_run` already cover this implicitly, but confirming it explicitly guards against a predicate bug that accidentally strips everything on no-match).

Break-it B1 (SSH on the Mini) needs no separate test: the strip happens inside `run_helper`, the one function every transport (local WezTerm spawn, SSH + `open -a WezTerm`) ultimately runs the command through — tests 1-10 exercise that function directly, independent of transport.

## Task List

1. Add `--keep-claude-env` to the shared `argparse.ArgumentParser` in `main()` (`store_true`), and document it in the module docstring's usage line (`lib/helper_tab.py:6`).
2. Add `keep_claude_env: bool = False` to `run_helper()`; replace the `env = {**os.environ, ...}` build (`lib/helper_tab.py:92-94`) with the stripped (or pass-through) dict comprehension using the established `k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT")` predicate.
3. Add `keep_claude_env: bool = False` to `wrapper_script()`; append `"--keep-claude-env"` to the internal `_run` argv when set.
4. Add `keep_claude_env: bool = False` to `launch()`; thread it into both the `wrapper_script()` call and the `memory_ok()` call.
5. Add `keep_claude_env: bool = False` to `memory_ok()`; append `"--keep-claude-env"` to the requeue argv when set, so a memory-deferred relaunch doesn't lose the flag.
6. In `main()`, pass `a.keep_claude_env` into both the internal (`run_helper`) and outer (`launch`) call sites.
7. Write and land tests 1-10 above.
8. Run `~/.agents/venv/bin/python -m pytest lib/tests/test_helper_tab.py -v` plus the project's full suite per `feedback-full-suites-before-hand-merge` (this is going through the normal PR gate, not a hand-merge, but the local pre-check still applies).
9. Outside this PR (untracked, not part of the diff): edit `~/.agents/logs/laptop-tix/run-resume.sh` to remove its now-redundant `for v in ${(k)parameters[(I)CLAUDE_CODE_*]} CLAUDECODE; do unset $v; done` stripping loop, once the fix above is merged and live.