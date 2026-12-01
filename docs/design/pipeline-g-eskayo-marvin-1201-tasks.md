1. `lib/job_events.py`: add `_Run.metrics(peak_rss=None, cpu_time_s=None, wall_time_s=None)`, merged into the record at `_finish()`. (Tests: 7.)
2. `lib/job_reservation.py` (new): lease schema, `_lock()`/`acquire()`/`release()`/`all_leases()`/`committed_bytes()` with corrupt-file skip-and-report and PID reaping via `dispatch_concurrency.partition_alive`. (Tests: 1, 3, 4, 10, 12, 13, 15.)
3. Same file: `needs_for(job)` — p95 memory/CPU/duration from `job_events` records, catalog `needs_override` support, machine ceiling cap, small default for no-history jobs. (Tests: 2, 7, 12.)
4. Same file: `lease_conflict()` using `test_slot.free_memory()`, for `memory_guard`'s new gate. (Tests: 9, 14.)
5. Same file: `drop_priority()`/`restore_priority()` (taskpolicy / renice+ionice) and `pause()`/`resume()` (SIGSTOP/SIGCONT), each best-effort and non-raising. (Tests: 6, 11.)
6. Same file: the owner-first ladder context manager (rung 1 → rung 2 soft `place()` call → rung 3), undoing applied rungs in reverse. (Tests: 11.)
7. `lib/memory_guard.py`: add the lease-conflict gate (parallel to `merge_pending()`), new `_lease_message()`, wired into `guard()`/`check()`. (Tests: 9, 14.)
8. `lib/job_report.py`: wrap `run()` with acquire-before-start (fallback to `memory_guard.guard()` re-invocation when no room), an overrun watchdog thread (priority drop + one notify, non-reversing) alongside the existing stdout/stderr pumps, and release + `memory_guard.kick()` in `finally`; record metrics via `resource.getrusage(RUSAGE_CHILDREN)` after `proc.wait()`. (Tests: 2, 5, 7, 8, 11.)
9. `lib/job_catalog.py`: document the optional `needs_override` key (no behavior change here). 
10. `lib/health_checks.py`: `job_leases_card()` (mirrors `memory_pressure()`), wired into `evaluate_machine_state()`/`CHECK_NAMES`, plus the per-machine sweep snippet calling `job_reservation.py status`.
11. `lib/job_reservation.py` CLI: `status` (for Health) and `needs <job>` (debug).
12. Run the full test suite (lib + dashboard) before marking done, per the hand-merge rule.