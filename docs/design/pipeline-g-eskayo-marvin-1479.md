## North-star fit

**Reuses, before adding anything new:**
- `host_os.py`'s absolute-path-candidate pattern (`lsof_bin()` line 47, `tailscale_bin()` line 32) — same shape for `taskpolicy`/`nice` resolution, so launchd/systemd's bare `PATH` can never break it.
- `test_slot.workers()` (`lib/test_slot.py:186`) — the single existing sizing function (marvin#940); extending it, not writing a second one.
- `dispatch_concurrency.slots_in_use()` (`lib/dispatch_concurrency.py:371`) — already the local, no-SSH, pid-liveness-checked ticket count. This is the reuse target over `ticket_pipeline._local_slots_used()` (`lib/ticket_pipeline.py:804`, a bare `pgrep` count) because it returns per-machine, per-task records `main_health` can also write into (requirement D), not just an integer.
- `evidence_capture.run_timed` (`lib/evidence_capture.py:133`) — already the one choke point every ticket test run and the merge gate's pytest pass through; wrapping its `cmd` is the single edit, not a new runner.
- `build_type_measure.parallel_args` (`lib/build_type_measure.py:82`) — **already clean on current `main`**: no `inspect.signature` hack (that was only ever on the stale backup branch), already takes an explicit `workers` callable, already reads `MARVIN_TEST_WORKERS` first. It needs one change: pass `background=True` and a `busy` count into `test_slot.workers()`.
- `SSH_OPTS` (`lib/task_dispatch.py:52`) — already the single constant every SSH call in that file uses; the new retry helper wraps it rather than duplicating flags.

**Simplest sufficient approach:** one OS-priority wrapper (`host_os`), one sizing function (`test_slot.workers`), one SSH retry helper — each at the single point every caller already goes through, not a patch per caller.

**Where it spends vs. saves:** spends a little (background-QoS suites run ~1.5–2× longer per Gil's decision; one extra `dispatch_concurrency` read per worker-count call) to save the thing that's actually scarce: a reachable Mac. No new files beyond tests; no new daemon or service.

**Phone-OS / capability fit (NS2, NS3):** this is reliability plumbing — it keeps machines reachable and keeps dispatch from stacking tickets on top of hidden load (`main_health` currently invisible to `device_status`). It doesn't change what the user does; it stops MARVIN's own work from locking Gil out of his own Mac. Clear net gain, no tradeoff against user capability.

**Correction to the ticket's own framing:** none needed — the ticket's "Purpose" and "How we'll try to break it" match what's actually in the code (confirmed below).

## Current code state (verified by reading every file this ticket touches, not assumed)

`main` (this worktree) has **none** of the fix yet — I diffed it against `origin/backup/pipeline/g-eskayo/marvin#1479-20261202` (the abandoned WIP) to confirm:

| File | State on `main` today |
|---|---|
| `lib/host_os.py` | No priority helper at all (ends at line 72, `memory_dir`). |
| `lib/test_slot.py:186` `workers()` | Memory-only fit, no `background`/`efficiency_cores`/`busy` params, no `--background` CLI flag. |
| `lib/main_health.py:101` `_run_suite_in_slot` | `subprocess.run(["nice", "-n", "10", str(VENV_PY), ...])` — bare `"nice"` (not absolute), no sizing change, no task record (so `device_status` reads it as idle — exactly Gil's 2026-12-02 live finding). |
| `lib/build_type_measure.py:82` `parallel_args` | **Already clean** — no `inspect` hack, explicit `workers` param. Only needs `background=True` + `busy` wired through. |
| `lib/ticket_pipeline.py:703` `_build_wrapper_command` | Builds a plain shell string (`"MARVIN_RUN_ID=... python run_ticket.py N > log 2>&1"`), no priority prefix. |
| `lib/task_dispatch.py:532` `_run_remote` | No retry anywhere; every SSH call (`_read_remote_dispatch_state:113`, `machine_load:206`, and the three calls inside `_run_remote`) uses a single `ConnectTimeout=5` + `timeout=10` and gives up. |
| `lib/evidence_capture.py:133` `run_timed` | `subprocess.Popen(cmd, ...)` — `cmd` not wrapped. |
| `lib/dispatch_concurrency.py:371` `slots_in_use()` | Exists, correct, stdlib-only — ready to reuse as-is. |

So this is a clean rebuild, not a patch of partial work — the backup branch is not worth cherry-picking (its only non-trivial logic, `test_slot.workers(concurrent=...)`, inverts in a way the review already flagged, and `build_type_measure.py` has since been refactored past the bug it was working around).

**Decisions:** Gil already decided every open design question in the thread (QoS = `taskpolicy -b`/`nice` fallback; SSH retry = 20 s; min workers = 2; `main_health` *waits* rather than running concurrently; scope = ticket runs + `test`/`bench` jobs only; reserve = 1 core). No new Decisions block — nothing here requires the owner's choice.

**One judgment call I'm making (not a Decision, an implementation detail):** `_build_wrapper_command` builds a *shell string* that `task_dispatch` executes as a remote bash script — the priority prefix there must be resolved by the shell **on the target machine at run time**, not precomputed by the dispatcher (which may be a different Mac). I'll add `host_os.low_priority_shell_wrapper(cmd: str) -> str` that renders the *same* `TASKPOLICY_BIN`/`NICE_CANDIDATES` constants as an `if [ -x ... ]; then exec ...; elif ...; else exec ...; fi` shell snippet, so there's exactly one set of absolute-path constants (not one in Python logic and a second copy hand-written in shell) even though this one call site needs string form instead of the list form `low_priority_cmd()` returns for every other (in-process, Python `subprocess`) caller.

## The one requirement that has already broken this ticket three times — new tests must cover it explicitly

Gil's own live run (2026-12-02, `main_health.py refresh` under real `nice -n 10`) found **32 failures** that don't happen at normal priority, naming `test_disk_ledger.py::test_du_runs_at_low_priority[*]`, `test_du_nice_under_reports_cause_on_failure`, all of `test_disk_trim.py`/`test_disk_triggers.py`, and `test_test_harness.py::test_du_on_a_temp_folder_still_runs`.

I read these:
- `test_disk_ledger.py:314` `test_du_runs_at_low_priority` **already** computes a relative baseline (`start = max(parent_nice, os.nice(0))`, line 318) — a prior fix (`ab043bfe`) for exactly this class of bug. It still broke live. Likely cause: `taskpolicy -b` (background QoS) doesn't move `os.nice()` at all — it's a separate XNU QoS class — so a child spawned under a `taskpolicy -b`'d parent and then `os.nice(10)`'d (`disk_ledger.py:58`, inside `_bounded`'s `preexec_fn`) can land somewhere the `os.nice(0)`-based relative math never anticipated. This needs verifying for real, not reasoned about in the abstract.
- `test_disk_trim.py:189` and `test_test_harness.py:39` assert **hard wall-clock budgets** (`< 8`, `--timeout 2` on a real subprocess) against real subprocess scheduling — these aren't about nice values at all; they break because background-QoS/niced scheduling genuinely runs slower, and the budget has no slack for it.

These are two different failure classes, and the fix for each is different. Tests first, both kinds:

## Tests to write first (red before any implementation)

**`test_host_os.py`** (new)
1. darwin, `taskpolicy` executable → `low_priority_cmd(cmd)` returns `[TASKPOLICY_BIN, "-b", *cmd]` (absolute path, never bare `"taskpolicy"`, never `-p <pid>`).
2. darwin/linux, `taskpolicy` absent, `nice` at an absolute candidate → `[nice_path, "-n", "10", *cmd]`.
3. Neither binary present (isolated PATH dir, faked `os.access`) → `cmd` unchanged, one log line, and running it actually executes (exit 0, not 127).
4. `low_priority_shell_wrapper(cmd_str)` renders valid shell: run it for real via `subprocess.run(["sh", "-c", wrapper])` with a trivial `cmd_str` and assert exit 0, on a host with and without `taskpolicy`/`nice` faked out of `PATH`.
5. A real subprocess run through `low_priority_cmd` is measurably lower than the parent: darwin reads via `taskpolicy -G <pid>` or `ps -o nice=`; assert *relative*, not an absolute constant.

**`test_test_slot.py`**
6. Table test for `workers(free_bytes, cores, efficiency_cores, background, busy)`: M4-shaped inputs (10 cores, 6 E-cores) background+busy=1 → 6; busy=2 → 3; `background=False` → `cores - CORE_RESERVE`; low-memory case still wins when it's the binding constraint.
7. `busy` of 0/-1/-10 all behave as busy=1; `efficiency_cores` 0/None falls back to `cores`; `cores` 0/None falls back to `UNKNOWN_WORKERS`; result is never below `MIN_WORKERS` (2, per Decision) and never above `cores`.
8. CLI `python lib/test_slot.py workers --background`, run as a **real subprocess with `lib/` as `sys.path[0]`** (the actual merge-gate invocation shape), against a fake tasks dir with one live record (`os.getpid()`) and one dead pid → prints the busy=1 value; two live records → prints the busy=2 value; assert no "unavailable" fallback line got logged (the import really resolved).
9. CLI with a faked `dispatch_concurrency.slots_in_use` that raises → logs once, falls back to busy=1, does not raise.

**`test_main_health.py`**
10. `_run_suite_in_slot`'s subprocess call goes through `host_os.low_priority_cmd` — assert via a captured `subprocess.run` call that no bare `"nice"` string literal appears anywhere in the argv, only the resolved absolute path.
11. While `main_health` holds the slot, it has written a task record (`dispatch_concurrency` shape, `need: "test"`) that `slots_in_use()`/`refresh_dispatch_state_summary()` picks up — i.e. `device_status` must NOT read the machine as idle while this runs. Record is gone after.
12. **Collision, per Decision `mainhealth`:** a ticket is running on this Mac → `main_health.refresh` waits (does not start concurrently, is not killed, is not moved to another machine).

**Real-throttle regression suite (the one that's bitten this ticket three times — new, run for real, not simulated)**
13. Run the existing `test_disk_ledger.py::test_du_runs_at_low_priority` parametrize set, `test_disk_trim.py`, `test_disk_triggers.py`, and `test_test_harness.py::test_du_on_a_temp_folder_still_runs` / `test_the_per_test_timeout_plugin_is_installed_and_set` as a **real subprocess** (`python -m pytest <file>`) whose **parent** is first wrapped with `host_os.low_priority_cmd` (both the `taskpolicy -b` branch and the `nice -n 10` fallback branch, forced via `PATH` manipulation) — not the existing fork-and-simulate trick in `_du_nice_under`, which can't actually lower itself below the real process's inherited state. Every failure this surfaces gets fixed at its source:
    - `disk_ledger.py`'s nice-value assertions become relative to the *actual* scheduling priority read at test start (`os.getpriority`), not to `os.nice(0)` alone, and must hold under **both** QoS mechanisms.
    - The wall-clock-budget assertions in `test_disk_trim.py`/`test_test_harness.py` get slack proportional to the throttle (or the specific subprocess they spawn is explicitly exempted from inheriting the outer QoS/nice, with a one-line comment saying why) — whichever is true of the real measured behavior, decided empirically in this step, not guessed.
14. Negative control: the same four files run **without** any wrapper still pass at today's exact assertions (proves nothing got loosened across the board, only the specific throttle-sensitive cases).

**`test_build_type_measure.py`**
15. `parallel_args(env={}, workers=lambda **kw: 3)` with a faked `dispatch_concurrency.slots_in_use` returning 2 live records → the injected `workers` is called with `background=True, busy=2`.
16. `MARVIN_TEST_WORKERS` present in `env` short-circuits straight to that value, `workers` never called.

**`test_ticket_pipeline.py`**
17. `_build_wrapper_command`'s returned string starts with the shell priority-wrapper (assert via `shlex`/substring on the rendered `if [ -x ... ]` snippet), wrapping the *whole* `run_ticket.py` invocation, not just the test step.
18. The wrapper snippet, actually run via `sh -c` with a trivial inner command on a host with `taskpolicy` present and a host with it faked absent, both exit 0 and the inner command actually ran (not swallowed).

**`test_task_dispatch.py`** (the `_ssh` helper — doesn't exist yet, built from scratch here, not "fixed")
19. Exit 255 + stderr `"Operation timed out"` then success → exactly two calls; the second passes `ConnectTimeout=20` and a `subprocess` timeout ≥ 30 s (20 + 10, per Decision `retry`=20s).
20. Exit 255 + `"Permission denied (publickey)"` → exactly one call, reported unreachable at once, no retry.
21. Exit 255 + timeout on **both** tries → unreachable, one hook-error line (not two), bounded total wall time via a fake clock.
22. `subprocess.TimeoutExpired` on the first try counts as a timeout and is retried once.
23. Exit 1 (the remote command itself failed, SSH connected fine) is never retried.
24. All four call sites (`_read_remote_dispatch_state`, `machine_load`, the two SSH calls inside `_run_remote`) route through the same `_ssh` helper — assert by patching the helper once and seeing every call site use it, not by re-testing each site's unrelated logic.

**`test_evidence_capture.py`**
25. `run_timed`'s `cmd` is wrapped via `host_os.low_priority_cmd` before `Popen`; the wrapped child is still correctly killed as a whole process group on timeout (the wrapper `exec`s, so the pid stays the job's pid — assert by actually timing one out and checking no orphan survives).
26. Error messages on failure/timeout show the **original** command, not the priority-wrapper argv.

**Verify fails when code changes without a test changing** — every numbered item above must go red against today's `main` before anything in the Task List below is written.

## Task List

1. `host_os.py`: add `TASKPOLICY_BIN`, `NICE_CANDIDATES` constants and `_nice_bin()`, `low_priority_cmd(cmd: list[str]) -> list[str]` (list form, for in-process `subprocess` callers), and `low_priority_shell_wrapper(cmd: str) -> str` (shell-string form, for the one remote-dispatch call site), both resolved from the same constants. One log line when neither binary exists.
2. Write tests 1–26 (red).
3. `test_slot.workers()`: add `background`, `efficiency_cores`, `busy` params and `MIN_WORKERS=2`/`CORE_RESERVE=1` constants (Decisions `min-n`, `reserve`); `background` path divides the E-core count by `busy`, non-background divides `cores - CORE_RESERVE` by `busy`; clamp to `[MIN_WORKERS, cores]`. CLI gains `--background`, lazily imports `dispatch_concurrency.slots_in_use()` for `busy` (narrowed `except Exception`, logged, falls back to busy=1), with `sys.path[0] == lib/` import shape matched by test 8.
4. `main_health.py`: wrap `_run_suite_in_slot`'s subprocess call with `host_os.low_priority_cmd`; size with `test_slot.workers(background=True, busy=1)` (main_health never runs concurrently with itself — single-flight already enforced); write/clear a `dispatch_concurrency`-shaped task record while holding the slot (requirement D); make it wait (not run, not move) while a ticket is running on this machine (Decision `mainhealth`).
5. `build_type_measure.parallel_args`: pass `background=True` and `busy=max(1, len(dispatch_concurrency.slots_in_use()))` into the injected `workers` call.
6. `ticket_pipeline._build_wrapper_command`: wrap the whole returned command string with `host_os.low_priority_shell_wrapper`.
7. `task_dispatch.py`: add `_ssh(host, cmd, *, timeout)` with the timeout-only, exit-255-and-"timed out"-only, single retry at `ConnectTimeout=20` (Decision `retry`); route `_read_remote_dispatch_state`, `machine_load`, and both SSH calls in `_run_remote` through it.
8. `evidence_capture.run_timed`: wrap `cmd` with `host_os.low_priority_cmd` before `Popen`; keep error/kill behavior pointed at the original command (tests 25–26).
9. Run test 13/14 (the real-throttle regression suite) and fix whatever it finds in `disk_ledger.py`/`test_disk_ledger.py`/`test_disk_trim.py`/`test_test_harness.py` — relative-priority assertions and/or throttle-aware slack, decided by what's actually measured, not guessed.
10. `rg -- '"-n", |-n (auto|[0-9]+)|os\.cpu_count|nice' lib/ dashboard/webhook-server/merge.js` — confirm every full-suite launcher now goes through `test_slot.workers()`/`host_os.low_priority_cmd`, or is listed as out of scope (box builds only, per the original plan's table — the box isn't a Mac anyone SSHes to).
11. Run the full Python suite locally (not just touched files) under both `taskpolicy -b` and `nice -n 10` wrapping the whole run, to catch any other throttle-sensitive test the four named files didn't cover; fix or justify each.
12. On the laptop by hand: start a ticket-sized suite under the new wrapper and confirm `ssh macbook-pro true` answers within 5 s throughout (the acceptance criterion's literal measurement); record peak load and suite duration next to Gil's 2026-12-01/12-02 numbers.
13. Design doc at `instance/docs/plans/1479-low-priority-builds-<date>.md`: what the code actually does, no agent chatter — supersedes the abandoned 2026-12-02 draft.