1. `lib/worktree_lock.py`: `acquire()` + `holder()`, built on the flock-on-fd pattern from `code_sync._run_lock`, keyed by `(repo_path, branch)` under `.git/marvin-worktree-locks/`.
2. `lib/tests/test_worktree_lock.py`: tests 1–4, 7–9 above (real-subprocess test included).
3. Wire `sandbox_orchestration.execute_ticket` to acquire the lock around the whole per-ticket body; on `held=False`, return a non-passing result naming the holder (per the `lock-wait` Decision).
4. `lib/tests/test_sandbox_orchestration.py`: test 8, plus a collision test for two `execute_ticket` calls on the same ticket.
5. Wire `cleanup_sweep.sweep_worktrees` to check `worktree_lock.holder()` before `remove_worktree`/`backup`, downgrading to `"review"` with the holder named when locked.
6. `lib/tests/test_cleanup_sweep.py`: tests 5, 6, 10.
7. `lib/tool_coverage.py`: `declared_tools()` (AST scan + indirection resolution), `local()`, `_remote()`, `everywhere()`, `rows()`.
8. `lib/tests/test_tool_coverage.py`: tests 11–16.
9. Register the `tools:coverage` tuple in `health_checks.default_checks()`; apply the severity policy from the `coverage-severity` Decision.
10. `lib/tests/test_health_checks.py`: card appears in `default_checks()`'s list, `run_all()` output shape, asleep-Mac skip via `reach`.
11. Update `docs/adr/` (new short ADR or an addition to the existing #826 pipeline ADR) recording the lock-key choice (`.git`-based, not worktree-internal) and the tool-coverage scope decision (names only, not paths), per CONTEXT.md's domain-doc convention.