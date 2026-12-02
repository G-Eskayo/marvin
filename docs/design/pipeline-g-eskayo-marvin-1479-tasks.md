1. `lib/host_os.py`: add `low_priority_prefix()` + tests.
2. `lib/test_slot.py`: add `local_ticket_builds()`, extend `workers()` with the `tickets` cap; update `test_workers_follow_free_memory`'s parametrization to pin `tickets=1`; add the new tests above.
3. `lib/build_type_measure.py`: prefix `_pytest()`'s and `test_command_for()`'s commands (all three branches) with `low_priority_prefix()`; update/add tests asserting the prefix.
4. `lib/marvin_launcher.py`: prefix `cmd` for `ticket-planner`/`ticket-executor` only; fix the two positional-index test breakages (`test_launch_runs_claude_with_the_kind_marker_context_and_leash`, `test_default_executor_prompt_tells_it_to_stay_in_its_worktree_and_import_relatively`) and add the per-kind prefix test.
5. `lib/sandbox_orchestration.py`: merge sized `PYTEST_ADDOPTS` into the exec call's env in `_default_executor`; add the env test.
6. `lib/task_dispatch.py`: add `ssh_probe()`; switch `_run_remote`'s write step to it; add the retry/no-retry/timeout-fallback tests.
7. `lib/running_tickets.py`: switch `_remote_ps` to `task_dispatch.ssh_probe`; add its retry test.
8. `CONTEXT.md`: update the "Merges under memory pressure" glossary line.
9. Run the full local suite (`pytest lib/tests -q`) plus the dashboard/vitest check untouched by this change, to confirm no other positional-`cmd`-index test broke; fix any found the same way as step 4.