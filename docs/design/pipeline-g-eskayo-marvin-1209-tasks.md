1. Add `--keep-claude-env` to the shared `argparse.ArgumentParser` in `main()` (`store_true`), and document it in the module docstring's usage line (`lib/helper_tab.py:6`).
2. Add `keep_claude_env: bool = False` to `run_helper()`; replace the `env = {**os.environ, ...}` build (`lib/helper_tab.py:92-94`) with the stripped (or pass-through) dict comprehension using the established `k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT")` predicate.
3. Add `keep_claude_env: bool = False` to `wrapper_script()`; append `"--keep-claude-env"` to the internal `_run` argv when set.
4. Add `keep_claude_env: bool = False` to `launch()`; thread it into both the `wrapper_script()` call and the `memory_ok()` call.
5. Add `keep_claude_env: bool = False` to `memory_ok()`; append `"--keep-claude-env"` to the requeue argv when set, so a memory-deferred relaunch doesn't lose the flag.
6. In `main()`, pass `a.keep_claude_env` into both the internal (`run_helper`) and outer (`launch`) call sites.
7. Write and land tests 1-10 above.
8. Run `~/.agents/venv/bin/python -m pytest lib/tests/test_helper_tab.py -v` plus the project's full suite per `feedback-full-suites-before-hand-merge` (this is going through the normal PR gate, not a hand-merge, but the local pre-check still applies).
9. Outside this PR (untracked, not part of the diff): edit `~/.agents/logs/laptop-tix/run-resume.sh` to remove its now-redundant `for v in ${(k)parameters[(I)CLAUDE_CODE_*]} CLAUDECODE; do unset $v; done` stripping loop, once the fix above is merged and live.