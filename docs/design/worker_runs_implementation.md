# Worker Runs Implementation Status

## Overview
This document tracks the implementation of the worker_runs liveness monitoring system (marvin#920) for detecting dead and stuck workers across MARVIN's pipeline.

## Implementation Status

### ✅ Step 1: worker_runs.py module
- **Status**: Complete
- **Location**: `lib/worker_runs.py`
- **Includes**:
  - `WorkerRun` class with atomic write-under-lock persistence
  - `start(kind, run_id, ...)` to create worker records
  - `progress()` to mark ongoing activity
  - `finish(status)` to mark completion
  - Pure `evaluate(record, now, progress_check=None)` function implementing:
    - Dead detection (process ended without finish())
    - Stuck detection (no progress for amber/red time limits)
    - Per-kind limits: builder/helper 15·45 min, agent 10·30 min, job 3×·6× usual
    - Progress check with at-most-2-resets mechanism
    - Clock skew handling (clamp age to 0)
    - Unreachable host detection (stays grey)

### ✅ Step 2: Pipeline builder wiring
- **Status**: Complete
- **Location**: `lib/run_ticket.py`
- **Changes**:
  - Import `worker_runs` module
  - Add `_CURRENT_RUN` module variable for tracking
  - Add `_record_progress()` helper function
  - Wrap `main()` execution with `worker_runs.start()`/`finish()`
  - Call `_record_progress()` after each `ts.record_stage()` call (9 locations)
  - Tracks: kind="builder", project, ticket_number, PID

### ✅ Step 3: Chat helper wiring
- **Status**: Complete
- **Location**: `lib/helper_tab.py`
- **Changes**:
  - Import `worker_runs` and `machine_profile`
  - Switch from `subprocess.run()` to `Popen()` to capture child PID
  - Create helper_run record with PID
  - Call `finish()` on completion
  - Tracks: kind="helper", pid=child PID, machine, run_id from group+title
  - Add 30-second timeout to `--on-exit` subprocess.run call

### ⚠️ Step 4: Spawned agent wiring
- **Status**: Design documented, implementation deferred
- **Notes**: 
  - Agents are spawned by the Agent tool (external to this repo)
  - Implementation would need to be in the task dispatch layer or agent launcher
  - Approach:
    1. At agent spawn: call `worker_runs.start(kind="agent", run_id=task_id, ...)`
    2. At each agent step: call `worker_runs.progress()` via agent's progress reporting
    3. At agent completion: call `worker_runs.finish(status)` 
    4. Progress check: read transcript file size/mtime via local filesystem (or wezterm_cli for helpers)
  - Transcript path would be `~/.claude/projects/<project-id>/<session-id>.jsonl`
  - Alternative: agents could auto-track via a wrapper in their task context
  - Deferred: requires coordination with task/agent infrastructure team

### ✅ Step 5: Scheduled job wiring
- **Status**: Complete
- **Location**: `lib/job_events.py`
- **Changes**:
  - Add `read_runs(job, directory)` function for read_runs history (used by worker_runs for job limits)
  - Add `_worker_run` field to `_Run` class
  - Add worker tracking in `job_run()` context manager:
    - Call `worker_runs.start(kind="job", run_id=job, project=job)`
    - Call `progress()` from `step()` method
    - Call `finish()` at context manager exit
  - Tracks: kind="job", project=job_name

### ✅ Step 6: Busy flag replacement (Option B: parallel)
- **Status**: Complete
- **Location**: `lib/ticket_pipeline.py`
- **Changes**:
  - Updated `_local_busy()` to check both old flag AND new worker_runs records
  - Updated `_local_slots_used()` to try worker_runs first, fallback to pgrep
  - Both functions call `worker_runs.evaluate()` to get real status
  - Non-red statuses (green/amber/unknown) count as busy/live
  - Option B selected: runs both mechanisms in parallel for safety

### ✅ Step 7: Helper timeout
- **Status**: Complete
- **Location**: `lib/helper_tab.py`
- **Changes**:
  - Added `timeout=30` to on-exit subprocess.run call
  - Wrapped in try/except for `TimeoutExpired`
  - Preserves "must never change the helper's result" convention

### ✅ Step 8: Health check
- **Status**: Complete
- **Location**: `lib/health_checks.py`
- **Changes**:
  - Added `check_worker_liveness()` function:
    - Reads all live worker_runs records
    - Calls `evaluate()` for each record
    - Maps status to health severity: green→green, amber→yellow, red→red, unknown→yellow
    - Emits one result per worker: `worker:<kind>:<run_id>`
  - Registered in `default_checks()` list after dispatch lock check

### ✅ Step 9: Tests
- **Status**: Complete
- **Location**: `lib/tests/test_worker_runs.py`
- **Coverage**:
  - 26 pure unit tests for `worker_runs.evaluate()`:
    - Finished runs (passed/failed)
    - Dead process detection
    - Green phase (<15 min builders)
    - Amber phase with progress_check
    - Exhausted resets
    - Red phase
    - Unreachable hosts
    - Clock skew
    - Job limits from history
    - Progress check hangs
    - PID reuse scenarios
    - Malformed records
    - Multiple concurrent records
    - Full lifecycle (start→progress→finish→evaluate)
  - Integration test file: `test_worker_integration.py` (checks imports)

## Record Storage

Records are stored atomically in `~/.claude/logs/worker-runs/` with naming convention:
- `{kind}_{run_id}.json`
- Atomic write via temp file + rename under flock
- One file per run, never synced across machines
- Contents: kind, run_id, started_at, last_progress_at, finished_at, status, pid, machine, project, ticket_number, resets_used

## Limits and Rules

### Green phase
- Builder/Helper: 0-15 minutes of no progress
- Agent: 0-10 minutes of no progress
- Job: 0-(3× median historical duration)

### Amber phase (with progress_check opportunity)
- Builder/Helper: 15-45 minutes (can reset up to 2 times)
- Agent: 10-30 minutes (can reset up to 2 times)
- Job: 3×-6× median duration (can reset up to 2 times)

### Red phase (stuck)
- Builder/Helper: >45 minutes
- Agent: >30 minutes
- Job: >6× median duration

### Progress check
- Max 2 resets per worker per run
- On third amber hit: stays amber regardless of check result ("busy but not advancing")
- Hangs/exceptions treated as no evidence (goes amber if not reset)

## Next Steps (Not in Scope)

1. **Spawned agent tracking** - requires identifying Agent spawn infrastructure
2. **Fixes for dead/stuck workers** - out of scope (Vitals #874), not automated here
3. **Per-machine progress_check refinement** - could add more sophisticated detection:
   - Builder: dispatch log size growth
   - Helper: pane transcript growth + child CPU%
   - Agent: transcript file mtime/size growth
4. **Dashboard visualization** - Vitals tab (#873/#878) consumes this data

## Safety Notes

- All progress tracking is best-effort; failures are silent
- Recording failures never break the worker being tracked
- Atomic writes prevent partial/corrupted reads
- Both old busy flag and new records are checked for maximum safety
- Stale records on other machines never read (per-machine only)
- PID liveness checked by command line match, not bare PID (avoids reuse false positives)
