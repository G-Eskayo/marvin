# 0086 — Job resource reservations and escalation ladder prevent memory exhaustion

## Status

Accepted (2026-12-01)

## Context

The Mac mini hung completely on 2026-10-30 when multiple heavy jobs (helpers building, the merge gate testing, 
after-merge full suites) stacked up, consuming all available memory. The merge machinery starved its own merges 
because nobody was measuring what each job would consume beforehand or reserving room for them. `memory_guard` 
handles kernel-level pressure signals, but arrives too late when the problem is an application-level arithmetic: 
"can I start this job without starving others?"

A job's resource needs are predictable from its history: runs record peak RSS (memory), CPU time, and wall time, 
and p95 + margin gives a reasonable default. If a job overruns its lease, an escalation ladder (deprioritization, 
then place() for cross-machine migration pending #1198, then SIGSTOP) pauses it without killing it, making room 
for other work. The lease store lives in `~/.claude/reservations/`, one JSON file per active lease, mirroring the 
pattern that made `memory_guard`'s state simple and observable.

Leases integrate with `memory_guard` at the check() point: before starting work, `guard()` now refuses if 
reserved memory would exceed free space — same queueing path as pressure refusals, but proactive instead of reactive.

## Decision

1. **Lease store**: `~/.claude/reservations/` holds JSON files, one per active lease (job-pid.json). Format:
   ```json
   {
     "job": "daily-digest",
     "pid": 12345,
     "memory_mb": 2048,
     "duration_s": 3600.0,
     "acquired_at": 1234567890.0
   }
   ```

2. **Committed memory formula**: sum of memory_mb across all alive PIDs in lease files. Dead PIDs are reaped 
   before each consult (`reap_dead()`). Jobs without leases are not counted (backward compatible).

3. **Resource needs calculation** (`job_reservations.needs()`): 
   - p95 of historical peak RSS, with 1.2× margin
   - p95 of historical wall time, with 1.2× margin
   - Safe defaults (2GB mem, 1 hour duration) for empty history
   - Capped at 16GB mem and 24 hours duration
   - Job catalog's optional `needs_override` field validates and replaces auto-calculation

4. **Escalation ladder** (`yield_room()`):
   - **Rung 1**: `taskpolicy -b` on darwin / `renice 10 + ionice -c3` on Linux (deprioritize)
   - **Rung 2**: try-import `place(pid)` module for cross-machine migration (no-op if absent; #1198 plugs in here)
   - **Rung 3**: `SIGSTOP` if still short on memory
   - Restore in reverse (`restore()`), never stopping a job against itself

5. **Logging**: lease acquisition/release triggers `memory_guard.kick()` to drain queued work, keeping the 
   notification wait in sync with new availability.

6. **Health card**: `reservations_card()` in health_checks shows active lease count and total committed memory, 
   yellow when reservations exceed 8GB, green otherwise. No job is ever yanked back without its owner's say.

## Consequences

- Jobs start only when memory is provably available, not on a hope. Merge machinery no longer starves itself.
- History from `job_events` (peak RSS, times) automatically tunes future runs; no manual tuning needed.
- Leases decouple from tests: `test_slot.py`'s one-at-a-time worker-count math no longer blocks other machinery. 
  The Mini now has two independent queues: test slot (what runs in a test sandbox) and memory guard (what waits 
  for pressure), each queuing the work it cares about.
- Lease overruns pause (Rung 3) without killing. Jobs resume by `memory_guard.kick()` when siblings finish and 
  free room. A run that bursts 1.2× its lease gets paused mid-way, not restarted — `resource.getrusage()` measures 
  actual usage, so the next run adjusts its lease upward.
- Cross-machine migration (`place()` on Rung 2) is a future plug-in point. Until #1198, place() is absent and 
  Rung 2 is a no-op; a future implementer adds the module and jobs start migrating to the laptop automatically.
- Leases are observable: `job_reservations.status()` feeds Health and manual inspection. A stuck lease blocks work 
  until it's reaped (dead PID), and the owner can read which job is holding what.

## Notes

- Leases are per-machine. Distributed scheduling (which job runs where) is #1198; this ADR handles per-machine 
  contention only.
- A job without history gets safe defaults (2GB / 1h), never fails to start. As it runs, history builds and leases 
  tighten.
- The escalation ladder never kills a job or rolls back a transaction. SIGSTOP is a pause, not a loss. The job 
  owner can SIGCONT it at any time. `restore()` is called by `memory_guard.kick()` when space opens up.
