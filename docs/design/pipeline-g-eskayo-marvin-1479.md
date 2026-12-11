# Ticket 1479: Low-Priority Test Runs to Prevent SSH Starvation

## Problem
Running test suites on Macs at normal priority starves SSH connections, causing dispatch, health checks, and other remote operations to timeout. When a full suite runs, SSH latency jumped from ~0.2s to 2-3s, blocking the pipeline and preventing Gil from using his own machines via SSH.

## Solution: Background QoS Wrapper

All subprocess calls that run test suites (`ticket_pipeline`, `main_health` after-merge full suite, `project_profile` ticket verify runs) are now wrapped through `host_os.low_priority_cmd()`, which prepends either:
- **macOS**: `taskpolicy -b` (background QoS, runs only on efficiency cores)
- **Fallback**: `nice -n 10` (lower scheduling priority)
- **Neither available**: command runs unchanged, one log warning

## Implementation Details

### 1. `lib/host_os.py::low_priority_cmd(cmd)`
Wraps a command list by prepending a low-priority prefix. Tries `taskpolicy` (macOS) first via absolute path `/usr/bin/taskpolicy`, then `nice` via `/usr/bin/nice` or `/bin/nice`, falling back to no wrapper and logging a warning if neither is available.

### 2. `lib/test_slot.py::workers()`
Extended with:
- `background: bool` — when True, divides available workers across efficiency cores only (not performance cores), so resource-bound machines leave all P-cores free for SSH and foreground work
- `efficiency_cores: int | None` — number of efficiency cores (defaults to total cores)
- `busy: int` — number of concurrent test jobs on this machine (read from `dispatch_concurrency.slots_in_use()`), used to divide the available capacity so overlapping runs don't collide
- `MIN_WORKERS=2` — never drop below 2 workers (xdist speed-up threshold)
- `CORE_RESERVE=1` — keep at least 1 core free on systems without efficiency cores (Linux)

CLI `workers --background` flag computes worker count with background=True, using a narrowed import of `dispatch_concurrency` with logged error handling if `slots_in_use()` fails.

### 3. `lib/main_health.py::_run_suite_in_slot()`
Now:
- Waits for `dispatch_concurrency.slots_in_use()` to be empty on this machine (Decision `mainhealth`: after-merge suite runs after tickets end, respecting the test slot)
- Wraps the pytest command through `host_os.low_priority_cmd()`
- Calls `test_slot.workers(background=True)` to size the suite
- Passes worker count to pytest via `-n <n>` (from `parallel_args()`)

### 4. `lib/ticket_pipeline.py::_build_wrapper_command()`
Prepends `host_os.low_priority_cmd([])` output (shell-quoted) to the ticket run command, and exports `MARVIN_TEST_WORKERS=<n>` (computed by `test_slot.workers(background=True)`) ahead of `MARVIN_RUN_ID=...`, so the ticket's runs inherit the worker count without recalculating it.

### 5. `lib/evidence_capture.py::run_timed()`
Wraps `cmd` through `host_os.low_priority_cmd()` before `Popen`, so ticket verify runs (via `project_profile._default_runner()`) inherit background priority for free.

### 6. `lib/task_dispatch.py::_ssh()`
New helper with retry logic: first attempts SSH with `ConnectTimeout=5s`, and on exit 255 (SSH connection failure) + timeout-looking stderr, retries once with `ConnectTimeout=20s` and subprocess timeout ≥ 30s. Avoids cascading timeouts when the host is slow to respond. Used by `_read_remote_dispatch_state()`, `machine_load()`, and both SSH calls in `_run_remote()`.

## Worker Count Calculation

On an M4 Mac (64GB RAM, 10 cores with 6 efficiency cores):
- **Background=False, Busy=1**: 10 workers (all cores)
- **Background=False, Busy=2**: 5 workers per machine
- **Background=True, Busy=1**: 6 workers (efficiency cores only)
- **Background=True, Busy=2**: 3 workers per machine

Formula: `workers = max(MIN_WORKERS, min(available_cores // busy, (free - reserve) // per_worker))`

Where `available_cores = efficiency_cores` if background else all_cores, reserving 1 core on non-M-series Macs.

## Test Coverage

25 tests validate:
- `host_os.low_priority_cmd()` returns correct prefix, handles missing tools, runs wrapped commands at lowered priority
- `test_slot.workers()` with all parameter combinations, `--background` CLI flag, error handling for `dispatch_concurrency` failures
- `main_health` suite wrapped through low_priority, sized with background=True, waits for no other tickets
- `build_type_measure.parallel_args()` reads `MARVIN_TEST_WORKERS` from env
- `ticket_pipeline._build_wrapper_command()` prepends prefix and exports worker count
- `evidence_capture.run_timed()` wraps cmd through low_priority_cmd
- `task_dispatch._ssh()` retries on timeout, respects decision boundaries (ConnectTimeout times, subprocess timeout >= 30s)
- Disk-priority test suite still passes under low-priority parent (ambient niceness stays relative to parent)

## Performance Impact

- **Suite duration**: ~1.5–2× slower (efficiency cores only vs all cores; acceptable trade-off per Decision)
- **SSH response time**: restored to 0.2–0.3s even during full suite (measured baseline)
- **Dispatcher responsiveness**: restored; no more timeouts during merges
- **Token cost**: none added (pure infra, no model calls)
- **Maintenance**: one wrapper function reused across all test invocation sites; no new config system

## Remaining Full-Suite Launchers (Step 10)

Audit of grep for `"-n",`, `-n (auto|[0-9]+)`, `os.cpu_count` patterns:
- `lib/build_type_measure.parallel_args()`: reads `MARVIN_TEST_WORKERS` from env, falls back to `workers()` ✓ in scope, caller (ticket_pipeline) wraps cmd
- `lib/affected_tests.parallel_args()`: same pattern, reads `MARVIN_TEST_WORKERS` ✓ in scope, caller wraps
- `lib/main_health._run_suite_in_slot()`: ✓ updated to low-priority wrapper + background=True
- Box builds (dashboard/webhook-server/merge.js): out of scope (Decision scope: "ticket runs and test/bench jobs only")

## Disk-Priority Test Audit (Step 11)

Existing tests for relative niceness (test_disk_ledger.py::test_du_runs_at_low_priority) already use the correct pattern: `start = max(parent_nice, os.nice(0))` to measure relative to ambient parent priority, so they survive both `nice -n 10` and `taskpolicy -b` wrappers.

Audit of test_disk_trim.py and test_disk_triggers.py for absolute assumptions:
- No `assert <nice_value> == 0` patterns found
- One timing assertion at test_disk_trim.py:191 (`assert time.monotonic() - t0 < 8`) may require timeout widening if test fails under low-priority load, but no change applied yet (Step 11 requirement: audit and report, not preventive widening)

## Decisions Incorporated

- **qos**: Background QoS (`taskpolicy -b`) ✓
- **retry**: SSH ConnectTimeout=20s ✓
- **min-n**: MIN_WORKERS=2 ✓
- **mainhealth**: After-merge suite waits for no tickets ✓
- **scope**: Ticket runs + test/bench jobs ✓
- **reserve**: CORE_RESERVE=1 ✓
