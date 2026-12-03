1. `lib/test_slot.py`: add `local_concurrency()` (reads `dispatch_concurrency.slots_in_use()`, floor 1, catches any read/import failure to 1) and a `concurrency: int | None = None` parameter to `workers()` that caps `cores` at `cores // concurrency` before the existing memory-based `min()`, defaulting to `local_concurrency()` when not given.
2. `lib/tests/test_test_slot.py`: add tests 3–10 above.
3. `lib/task_dispatch.py`: add `RETRY_SSH_OPTS` (longer `ConnectTimeout`) and `_write_remote_script(host, remote_path, script)` wrapping the existing write call with the one-retry-on-255 rule; call it from `_run_remote` in place of the inline `subprocess.run`.
4. `lib/tests/test_task_dispatch.py`: add tests 11–15 above.
5. `lib/task_dispatch.py`: extend `_build_wrapper_script` with the self-detecting `taskpolicy -b -p $$` / `renice -n 10 -p $$` priority line before the final `(...) & wait "$!"` block.
6. `lib/tests/test_task_dispatch.py` (or a new `test_dispatch_priority.py` alongside it): add tests 16–20 above.
7. Apply the owner's answer to the `retry-scope` decision (extend the retry to `running_tickets.py` and/or the shared helper, if B or C is chosen) with matching tests.
8. Run the full `lib/tests` suite and confirm nothing in `test_main_health.py` / `test_build_type_measure.py` regresses (they should pass unchanged, per the compatibility check above).