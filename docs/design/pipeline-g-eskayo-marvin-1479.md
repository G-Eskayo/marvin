## North-star fit

**Reuses:** `host_os.py`'s existing "per-OS lookup in one place" pattern (`tailscale_bin`/`lsof_bin`: absolute-path candidates + `os.access` + `shutil.which` fallback) for a new `low_priority_cmd()` helper — no new module. `test_slot.workers()`'s existing free-memory sizing (`lib/test_slot.py:186-199`) gets one more cap rather than a parallel mechanism. `dispatch_concurrency.slots_in_use()` (`lib/dispatch_concurrency.py:371`, already reaps dead PIDs) is the existing source of truth for "tickets running on this machine" — no new tracking file. `evidence_capture.run_timed()` (`lib/evidence_capture.py:133`) is the one place every test/build subprocess the pipeline runs already goes through (`capture_test_results`, and `project_profile._default_runner` for other projects' verify steps) — wrapping happens there once, not at each caller. `task_dispatch._run_remote`'s existing `SSH_OPTS`/write_proc step (`lib/task_dispatch.py:52,536`) gets a retry, not a new dispatch path.

**Simplest sufficient approach:** four small, independent, pure-function-first changes at four existing choke points, no new subsystem. No new state file, no new serialization mechanism (the existing `test_slot` merges-first flock and `dispatch_concurrency` task records already carry everything needed).

**Resource cost:** saves wall-clock and reliability (an unreachable Mac currently drops the next dispatch entirely); spends a few lines per touch point. No added token/API cost — this is all local process/scheduling plumbing.

**User capability:** more capable — the pipeline keeps running tickets at the slot count Gil configured (`config/dispatch.json`) without the dispatcher silently losing a Mac; nothing is automated away from Gil that he'd learn from doing by hand.

**Ticket's own "North star" line** ("each machine runs as many tickets as its slots say and stays reachable while it does") matches the code: it's not stated as a fit section with reused files, so nothing to correct there.

## Decisions for the owner

None — the acceptance criteria and the two "break it" scenarios fully determine the design; no open design choice needs Gil's input.

## Tests FIRST (one per "how we'll try to break it" case, plus misuse the section didn't name)

**Case: "Two tickets start their test suites at the same moment on the laptop"**
1. `lib/tests/test_test_slot.py`: `workers(cores=8, concurrent=2, ...)` returns at most `cores // 2` (and still floors at 1 when memory alone would also floor at 1) — extend the existing `test_workers_follow_free_memory` parametrization with a `concurrent` column, default `1` so **every existing case keeps its current `want`** (no regression).
2. `lib/tests/test_build_type_measure.py`: `parallel_args()` divides by the live ticket count — inject a fake `dispatch_concurrency.slots_in_use` (via the module, monkeypatched) returning 2 records and assert the `-n` value is `cores // 2`, not `cores`.
3. Misuse: `concurrent=0` and `concurrent=-1` (a broken/empty count) must not divide-by-zero or return 0 workers — clamp to minimum 1 internally.

**Case: "A merge gate run on the Mini at the same time as two tickets"**
4. `lib/tests/test_test_slot.py`: the `workers` CLI subcommand, with two live (non-dead-PID) task records under a faked `dispatch_concurrency.TASKS_DIR`, prints a number `<= cores // 2`, matching what `pytestParallelArgs()` (merge.js) consumes.
5. Misuse: a **dead**-PID task record in the same directory must NOT count toward the divisor (reuses `dispatch_concurrency`'s existing reaping — assert it's excluded, not double-counted).
6. Misuse: `dispatch_concurrency` unreadable/missing directory → divisor falls back to 1 (never crashes the CLI, never prints 0).

**Priority (acceptance criterion 1 — build and tests below interactive priority, macOS and Linux)**
7. `lib/tests/test_host_os.py`: new `low_priority_cmd(cmd)` — on `darwin` with `taskpolicy` present, prefixes `["/usr/bin/taskpolicy", "-b", *cmd]`; on `linux` with `nice` present, prefixes `["/usr/bin/nice", "-n", "10", *cmd]` (mirrors the `_installed(monkeypatch, *paths)` helper already in that file).
8. Misuse: neither `taskpolicy` nor `nice` executable on this machine → returns `cmd` unchanged (never raises, never blocks the test run — "each dependency failing").
9. Misuse: `cmd` is empty / a single element → wrapping still produces a well-formed list (no index errors).
10. `lib/tests/test_evidence_capture.py`: `capture_test_results`/`run_timed` actually runs the wrapped command (assert via a fake `host_os.low_priority_cmd` that records the `cmd` it was given, or — on the real machine, since `taskpolicy`/`nice` are transparent wrappers — a real subprocess run (`python3 -c "print(...)"`) still parses correctly end to end, proving the wrap doesn't break output capture, exit-code handling, or the `TestTimedOut`/process-group kill behavior).
11. `lib/tests/test_evidence_capture.py` (or a new `test_project_profile.py` case): `project_profile._default_runner` → `run_timed` picks up the same wrapping (one choke point covers both marvin's own tests and another project's build/verify command).

**SSH retry (acceptance criteria 3 and 4)**
12. New section in `lib/tests/test_task_dispatch.py`: `_run_remote`'s write-script step, first `ssh` call exits 255 (simulated banner-exchange failure), second call (with a longer `ConnectTimeout`) succeeds → `_run_remote` returns `ok=True`, and the fake `subprocess.run` was called exactly twice.
13. Misuse: both attempts exit 255 → still ends as `unreachable=True` after exactly one retry (never loops, never silently hangs).
14. Misuse: the first attempt fails for a non-connectivity reason (e.g. a non-255, non-zero exit — a real remote error) → no retry is attempted (retrying only helps a connection-level stall, not a real script error).
15. Confirm the retry is scoped to the write-script probe only, not duplicated for the main remote command/async branch (those already get the right behavior from `_fall_back`/timeout handling — don't touch what isn't broken).

**Not unit-testable:** the ticket's "Measured" line (`ssh laptop true` answers within 5 s during a real test run) is an operational outcome of criteria 1+2 working together on real hardware under real load — noted in the PR as an observation to make post-merge, not asserted in a test.

## Task List

1. `lib/host_os.py`: add `TASKPOLICY_BIN = "/usr/bin/taskpolicy"`, `NICE_CANDIDATES = ["/usr/bin/nice", "/bin/nice"]`, a `_nice_bin()` helper (same shape as `lsof_bin`), and `low_priority_cmd(cmd: list[str]) -> list[str]`: `taskpolicy -b` prefix on macOS when present, else `nice -n 10` prefix when a `nice` binary is found (macOS or Linux), else `cmd` unchanged.
2. `lib/tests/test_host_os.py`: add the `low_priority_cmd` tests (cases 7–9 above).
3. `lib/evidence_capture.py`: in `run_timed`, wrap `cmd` with `host_os.low_priority_cmd(cmd)` before the `subprocess.Popen(...)` call (one line; keeps the existing `preexec_fn=_raise_nofile_limit` untouched — the two compose, since niceness/QoS set by the wrapper survives its own `execve` into the real command).
4. `lib/tests/test_evidence_capture.py`: add/extend a test confirming `capture_test_results` still parses output and honors timeouts with the wrap in place (case 10).
5. Confirm (no code change expected) that `project_profile._default_runner` → `run_timed` already gets the wrap "for free"; add the one assertion test (case 11).
6. `lib/test_slot.py`: add a `concurrent: int = 1` parameter to `workers()`; clamp with `max(1, concurrent)` before dividing; final return becomes `max(1, min(<existing memory/cores result>, cores // max(1, concurrent)))`.
7. `lib/tests/test_test_slot.py`: extend `test_workers_follow_free_memory`'s parametrization with a `concurrent` column (default `1`, preserving every current expected value), add new rows exercising `concurrent=2` and the `concurrent<=0` clamp (cases 1, 3).
8. `lib/test_slot.py`: in `main()`'s `workers` subcommand only (not inside the pure `workers()` function), lazily import `dispatch_concurrency`, compute `concurrent = max(1, len(dispatch_concurrency.slots_in_use()))` inside a `try/except Exception` (defaulting to `1` on any failure), and call `workers(concurrent=concurrent)`. This keeps `workers()` itself hermetic/pure for unit tests while giving the real CLI (used directly by `build_type_measure.py` and shelled out to by `merge.js`'s `pytestParallelArgs`) the live count.
9. `lib/tests/test_test_slot.py`: add the CLI-level tests (cases 4–6) using a faked `TASKS_DIR`/fake task records (matching `test_dispatch_concurrency.py`'s existing dead-PID fixture pattern) via `monkeypatch.setenv` or dependency injection into `main()`'s import path.
10. `lib/build_type_measure.py`: in `parallel_args()`, replace the bare `test_slot.workers()` call with one that resolves the same live `dispatch_concurrency.slots_in_use()` count (best-effort, default 1) and passes it as `concurrent=`.
11. `lib/tests/test_build_type_measure.py`: add the concurrency-aware test (case 2).
12. `lib/task_dispatch.py`: factor the write-script `ssh` call in `_run_remote` into a small retry: on the first attempt's `returncode == 255` (and only then), retry once with a longer `ConnectTimeout` (e.g. 20s) before falling through to the existing `unreachable=True` handling.
13. `lib/tests/test_task_dispatch.py`: add the retry tests (cases 12–15), injecting `subprocess.run` as the existing tests in that file already do.
14. Run the touched suites only (`lib/tests/test_host_os.py`, `test_evidence_capture.py`, `test_test_slot.py`, `test_build_type_measure.py`, `test_task_dispatch.py`) before relying on the merge gate's full run.