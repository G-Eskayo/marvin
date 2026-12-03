## North-star fit

**Reuses:**
- `lib/test_slot.py:workers()` — already the one choke point `build_type_measure.parallel_args()`, `main_health.parallel_args()` and the merge gate's `test_slot.py workers` CLI all call to size `pytest -n`. Extending it (rather than touching any of its three callers) means every consumer gets the fix for free — no caller-side changes needed.
- `lib/dispatch_concurrency.py:slots_in_use()` — already the authoritative "how many tickets are alive on this machine right now" reader (built for ADR 0052's parallel dispatch, ticket #1474). Reused instead of re-deriving ticket counts from `ps` or a new state file.
- `lib/task_dispatch.py`'s existing `unreachable=write_proc.returncode == 255` convention (line 541) — ssh's own reserved exit code for a connection-level failure, already relied on elsewhere in this file (`_classify_remote_exit`). The retry keys off the same signal, not a new heuristic.
- ADR 0078's already-*decided*-but-not-yet-*built* mechanism: "verifying candidates in the background at low OS priority (`taskpolicy -b`)". This ticket is the first to actually implement that decision, at `task_dispatch._build_wrapper_script` — the one place every dispatched command (local or remote, whichever OS) already passes through.
- `main_health.py`'s existing `nice -n 10` convention (its own after-merge suite is already niced) — reused as the Linux fallback level instead of inventing a new number.

**Why simplest sufficient:** one new helper in `test_slot.py` (`local_concurrency()` + a `concurrency` parameter on `workers()`), one new helper in `task_dispatch.py` (`_write_remote_script`), and ~6 lines added to the wrapper script template. No new files, no new state, no per-OS branching in the registry (the wrapper script self-detects `taskpolicy` vs falls back to `renice`, so it is correct on a Linux dispatch target too without needing to trust the registry's `os` field).

**Resource cost:** spends nothing extra at steady state — lowers priority of work that was already going to run, and the one retry only fires on an actual connection failure (bounded: one extra ≤25 s wait, only when the first attempt already failed). Saves machine-unreachable false positives and the cascading dispatch/claim-release failures they cause.

**Phone-OS direction:** indirectly — keeps a Mac answering SSH while it builds, which is the precondition for *any* remote-reachable, always-on MARVIN surface.

**More capable, not more passive:** this is pure infrastructure robustness; no behavior for Gil changes, no judgment is being automated away from him.

**Machine:** no new machine involved — fixes apply to whichever Mac task-dispatch already targets (today mac-mini-1 and macbook-pro-1).

## Scope note (what's *not* touched, and why)

- `lib/box_runner.py` (the merge gate's "extra runner" on mac-mini-2012, fixed `-n 8`) is a different, already-independently-governed subsystem — explicitly "never the gate's verdict," already has graceful offline/timeout handling, and the ticket's incident is about a ticket's *own* build/test run, not this trial runner. Left alone.
- `lib/box_build.py` (VM-based ticket builds on mac-mini-2012) already caps itself by `vcpus` in `config/dispatch.json`'s `box_builds` section, inside a disposable VM — a different isolation mechanism from the bare-OS Mac dispatch this ticket is about. Left alone.

## Decision for the owner

<!-- marvin:decisions -->
### retry-scope: Which SSH calls get the retry-with-longer-timeout?

The incident chains two failures: `task_dispatch._run_remote`'s script-write step (quoted in the ticket) **and** `running_tickets.py`'s separate `ps -axo command` read, which also uses `task_dispatch.SSH_OPTS` (5 s connect timeout) and is what actually marks the machine "unreadable" for the claim-release guard. Seven other files reuse the same `SSH_OPTS` constant (`cron_health.py`, `scanner_role.py`, `device_status.py`, `health_checks.py`, `box_runner.py`, `brief_fallback.py`, `history_store.py`).

- [ ] A: Just `task_dispatch`'s own dispatch write/exec calls (what the acceptance criteria literally name). Smallest diff; the priority/worker fixes (AC1/AC2) should make the 5 s timeout usually sufficient elsewhere too.
- [ ] B: `task_dispatch` + `running_tickets.py` (both legs of the quoted incident, since the second is what actually caused "the running-tickets reader marked the laptop unreachable").
- [ ] C: Every reader of `task_dispatch.SSH_OPTS`, via one shared retrying-ssh helper in `task_dispatch.py` that all of them call instead of raw `subprocess.run(["ssh", *SSH_OPTS, ...])`. Fixes the whole class at once; touches 8 files.

## Tests to write first

**From "How we'll try to break it":**
1. Two tickets start their test suites at the same moment on the laptop → `test_slot.workers()` with `concurrency=2` caps at `cores // 2` even when free memory alone would allow more (and `local_concurrency()` reading two live task records returns `2`).
2. A merge gate run on the Mini at the same time as two tickets → `local_concurrency()` counts all alive task records regardless of which one is "the merge," so the merge gate's own `test_slot.py workers` call also gets capped correctly with no caller-side change.

**Worker sizing (`test_slot.py`):**
3. Existing `test_workers_follow_free_memory` cases must still pass unchanged (concurrency defaults to reading live state, which is 0/empty in the test harness → clamped to 1 → no behavior change).
4. `concurrency=2`/`4` caps the result at `cores // concurrency`, below what memory alone would allow.
5. `concurrency=5, cores=1` → still returns `1`, never `0` (minimum floor).
6. A memory-based count smaller than `cores // concurrency` still wins (the two caps combine as a `min`, not an override).
7. A bad/misuse `concurrency` (`0`, `-3`) is clamped to `1`, never divides by zero or goes negative.
8. `local_concurrency()` counts alive task records only (reaping dead ones is `slots_in_use()`'s existing job — verify it's still exercised through this path with a live-pid record and a dead-pid record).
9. `local_concurrency()` returns `1`, not a crash, when `dispatch_concurrency` import/read fails (dependency failing).
10. Empty tasks dir → `1`.

**SSH retry (`task_dispatch.py`):**
11. First write attempt succeeds (`rc=0`) → exactly one `ssh` call, no retry.
12. First attempt is a connection failure (`rc=255`), second succeeds → exactly two calls, second one's argv carries the longer `ConnectTimeout`.
13. Both attempts fail with `rc=255` → `DispatchResult.unreachable is True`, exactly two calls total (bounded — never an unbounded retry loop).
14. A non-connection failure (`rc=1` — e.g. permission denied, disk full on the remote) → exactly **one** call, no retry (retrying a permissions problem just delays reporting it correctly; this is the "wrong permissions" misuse case).
15. End-to-end through `_run_remote`/`dispatch()`: a simulated slow banner exchange that fails once then succeeds results in `DispatchResult.ok is True` (full recovery path, not just the write step in isolation).

**Priority (`_build_wrapper_script`):**
16. The generated script is syntactically valid (`bash -n`).
17. With a fake `taskpolicy` stub on `PATH` (logs its own invocation), running the wrapper via `_run_local` with a trivial command invokes the stub with `-b -p` before the real command runs, and the run still exits `0`.
18. With `taskpolicy` absent from `PATH` but a fake `renice` stub present, the wrapper falls back to the `renice` stub (same invocation-logging approach), and still exits `0`.
19. With *neither* `taskpolicy` nor `renice` on `PATH` (both missing — misuse: the OS tool itself is gone), the wrapper still runs `{command}` and exits with the command's own code (the `|| true` guard must not abort the job).
20. Two wrapper scripts run concurrently (two ticket dispatches at once) each lower their own PID's priority independently without interfering with each other (covers break-it case #1 at the priority layer).

**Not unit-testable, noted rather than faked:** the literal "measured" criterion (`ssh laptop true` answers within 5 s during a real test run) is a live validation of AC1+AC2+AC3 working together under real OS scheduling and real network conditions — it isn't something a pytest assertion against a real laptop under load can honestly simulate, so it's verified by running a real ticket build on the laptop after this lands, not by a test in this PR.

## Task List

1. `lib/test_slot.py`: add `local_concurrency()` (reads `dispatch_concurrency.slots_in_use()`, floor 1, catches any read/import failure to 1) and a `concurrency: int | None = None` parameter to `workers()` that caps `cores` at `cores // concurrency` before the existing memory-based `min()`, defaulting to `local_concurrency()` when not given.
2. `lib/tests/test_test_slot.py`: add tests 3–10 above.
3. `lib/task_dispatch.py`: add `RETRY_SSH_OPTS` (longer `ConnectTimeout`) and `_write_remote_script(host, remote_path, script)` wrapping the existing write call with the one-retry-on-255 rule; call it from `_run_remote` in place of the inline `subprocess.run`.
4. `lib/tests/test_task_dispatch.py`: add tests 11–15 above.
5. `lib/task_dispatch.py`: extend `_build_wrapper_script` with the self-detecting `taskpolicy -b -p $$` / `renice -n 10 -p $$` priority line before the final `(...) & wait "$!"` block.
6. `lib/tests/test_task_dispatch.py` (or a new `test_dispatch_priority.py` alongside it): add tests 16–20 above.
7. Apply the owner's answer to the `retry-scope` decision (extend the retry to `running_tickets.py` and/or the shared helper, if B or C is chosen) with matching tests.
8. Run the full `lib/tests` suite and confirm nothing in `test_main_health.py` / `test_build_type_measure.py` regresses (they should pass unchanged, per the compatibility check above).