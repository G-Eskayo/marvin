## North-star fit

**Reuses, before adding anything new:**
- `lib/job_events.py`'s `_Run` accretive-setter pattern (`fail()`, `block()`, `summary()`) — I add one more setter, `resources()`, rather than a new recording path.
- `lib/dispatch_concurrency.py`'s `partition_alive()`/`_pid_alive()`/`_reap()` pid-liveness-reap pattern (already duplicated once in `lib/model_queue.py`, per its own docstring "mirrors dispatch_concurrency.py's partition_alive/reaping pattern") — reused a third time for lease files instead of copied a third time with new bugs.
- `lib/memory_guard.py`'s `check(level=_READ, swap=_READ)` **injectable-sentinel** pattern — the exact fix the owner's must-fix comment asked for — reused verbatim for the new free/committed-memory reads, and `guard()`'s refuse→enqueue→watch→kick flow is *extended* (one optional parameter) rather than duplicated into a second queue.
- `lib/test_slot.py`'s `DIR_ENV`/`DEFAULT_DIR` test-isolation shape (a module-level path under `Path.home()`, overridable by an env var) for the new lease directory — this already gets test isolation for free from `conftest.py:50-51`'s HOME swap, with zero new guard code needed for that specific must-fix point.
- `lib/health_checks.py`'s `_parse_memory_guard()` + `memory_pressure()` card pair (lines 1338-1452), fed by the `memory_guard.py status` shell probe at line 1269-1270 — the exact template for making leases "visible" in Vitals, reused rather than inventing a new display path.
- `sys.platform == "darwin"` branching already used in `lib/test_slot.py` (`free_memory()`) — reused for the `ru_maxrss` KB-vs-bytes split the ticket calls out.

**Simplest sufficient approach:** one new small module (`lib/job_reservations.py`) owns lease state and the byte-level "is there room" decision; `lib/job_needs.py` owns deriving a job's needs from history. Everything else (measurement, gating, display) extends an existing file at its existing extension point. No new queue, no new lock primitive, no new test-isolation mechanism.

**Where it spends/saves:** spends a little — one extra monitor thread per running job (bounded: wakes every few seconds, not polling a central resource) and one extra file read at four existing gate call sites. Saves materially: this is the fix for the two incidents (10-30 Mini hang, 11-09 laptop freeze) that have each already cost a hard restart and interrupted work, which is far more expensive than the guard's own footprint.

**Phone-OS direction:** low-relevance directly, but it's a precondition for north star 5 (every machine works, none overloaded), which is itself a precondition for running MARVIN unattended on a phone-class or always-on box.

**More capable or more passive:** more capable — this removes a failure mode (hangs, starved jobs) the owner currently has to notice and recover from by hand; nothing here takes a decision away from the owner that he'd rather make himself.

**A recorded premise that doesn't hold, flagged rather than worked around:** the ticket is "blocked by #1198's headroom reading, which is now ready" (owner comment, 2026-11-09). Checked now (2026-12-01): **#1198 is still open, `ready-for-agent`, with no `headroom()` or `place()` in the repo** — only its docs companion (#1199, north-star-5 text) merged. Likewise #1201's `owner-first` decision says the last rung is "paused... per #846's pause-not-kill design," but **#846 is still open as "design first," with no ADR and no SIGSTOP/SIGCONT code anywhere in the repo.** Neither blocker is a reason to stop: I build the full lease/escalation/visibility mechanism now, using only primitives that already exist (`memory_guard.read_level()`, `test_slot.free_memory()`) to decide "is there room" and to trigger the owner-first ladder, and I call the #1198 `place()` step through a deferred, best-effort import that quietly falls through to "it waits" (the ticket's own fallback) when `place()` doesn't exist. When #1198 lands, `job_reservations` gains real cross-machine placement with no changes to this ticket's code. I use only the one SIGSTOP/SIGCONT mechanism Gil already explicitly decided for this narrow case on #1201 itself — I do not attempt #846's broader design (deferring lane steps, pausing downloads, the watchdog tie-in), which stays open as its own ticket.

## Tests to write first

**From "How we'll try to break it":**
1. Two jobs scheduled for the same minute, each fits alone but not together → the second waits; both leases are taken under one lock (concurrent-take test against `job_reservations`'s flock).
2. A job whose history is one huge outlier run → needs use p95 over several runs, capped at the machine's ceiling, not the outlier.
3. The clock jumps / the machine sleeps mid-lease → expiry is wall-clock; a stale lease from before sleep is reaped by pid, not by a timer.
4. A corrupt or hand-edited lease file → ignored and reported, never blocks every other job's lease check.
5. A keep-alive service with no runs → never gets a lease, but its live RSS still lowers free memory everyone else reads.
6. Linux (the box) → `ru_maxrss` read as KB and normalized to bytes (vs. macOS bytes as-is); `taskpolicy` path only on Darwin, `renice`/`ionice` on Linux.

**From the Acceptance Criteria (each a named test):**
7. A run record carries peak memory, CPU time, wall time; `job_needs.needs()` derives p95 memory/duration from several recorded runs, with margin, and falls back to a small default with zero history.
8. With no room, a job's lease attempt fails, nothing starts, and the job is queued; it starts only on a later lease release or `kick()` — never on a timer (a fake clock that never advances must never start it).
9. While a lease is live, `memory_guard.guard(..., also=job_reservations.has_room)` refuses a helper/ticket that would eat into it, and queues it the same way pressure-refusals already queue.
10. A lease whose process is dead (killed, crashed) is reaped on the next `committed()`/`has_room()` read, and its memory is available again.
11. Escalation never kills: background-priority and pause/resume are the only two mechanisms exercised; a test asserts no `SIGKILL`/`SIGTERM` call exists on any ladder path.

**Misuse the ticket's list didn't name, that I'm adding:**
12. Bad/empty/huge job name or command to the new CLI entry points (`job_reservations.py`, `job_needs.py`) — reuse `job_report.py`'s existing `JOB_RE` validation rather than re-deriving it.
13. Two `release()` calls on the same lease (job ends, then a late retry call tries to release again) — idempotent, no crash, no double-`kick()` storm.
14. `os.wait4` replacing `proc.wait()` in `job_report.run()` must not change any of the 8 existing behaviors `test_job_report.py` already locks down (clean run, REFUSING, error-skip, non-zero exit, SIGKILL → rc 137, missing program, flood of output, bad job name) — run the existing suite unchanged as a regression gate, not just new tests.
15. `memory_guard.guard()`'s **existing** callers and tests, run with no `also=` argument at all, must be byte-for-byte unaffected (this is the exact regression the owner's must-fix comment found in a prior attempt: do not let any new byte-level read happen except through an explicitly injected parameter, and add a conftest guard that makes the real reads fail loudly if a test reaches them un-injected).
16. SIGSTOP applied, then the holder's *own* process dies before SIGCONT is sent (orphaned stopped process) — reaping a dead lease must not leave a job permanently stopped.
17. The escalation ladder undoes itself in exact reverse order when room returns mid-ladder (e.g., pressure clears while a job is at rung 2, not rung 3) — it must not apply rung-3 "cleanup" to a job that never reached rung 3.
18. `job_needs.needs()` called concurrently with `job_events.job_run()` writing a new run for the same job — reads the last-committed KEEP_RUNS snapshot, never a half-written file (reuse `job_events`'s existing lock-and-replace write, don't add a second one).

## Decisions

No new Decisions section — every open product question on this ticket (`needs-source`, `owner-first`, `overrun`) was already answered by the owner in the issue comments, and I'm not introducing a new product-level choice. The #1198/#846 gaps above are sequencing judgment calls with a safe, reversible default (fail through to "it waits," narrow SIGSTOP/SIGCONT only), not choices Gil needs to pick between.

## Task List

1. **`lib/job_catalog.py`** — add an optional `"reservation": {"memory_mb": int, "cores": int}` key to any `JOBS` entry, read-only override consumed by `job_needs`.
2. **`lib/job_needs.py` (new)** — `needs(job) -> {"memory_bytes", "cores", "duration_s"}`: catalog override first; else p95 of up to `KEEP_RUNS` recorded runs from `~/.claude/logs/jobs/<job>.json` with a margin and a cap at the machine's ceiling; a small hard-coded default with zero history. Pure function, fully unit-tested (tests 2, 7).
3. **`lib/job_events.py`** — add `_Run.resources(peak_rss_bytes, cpu_seconds, wall_seconds)` setter (same shape as `summary()`), stored in the run record; `job_run()`/`_finish()` unchanged otherwise.
4. **`lib/job_report.py`** — replace `proc.wait()` with `os.wait4(proc.pid, 0)` + `os.waitstatus_to_exitcode(status)`, set `proc.returncode = rc` immediately after (avoids a double-reap `ECHILD` on GC); normalize `rusage.ru_maxrss` to bytes per platform; call `rec.resources(...)`. Before starting the child: call `job_needs.needs(job)` and `job_reservations.reserve(job, needs)`; on refusal, queue via the same mechanism as test 8 and return without running; on success, start a lightweight monitor thread alongside the existing stdout/stderr pump threads that (a) samples RSS/elapsed periodically, (b) applies the overrun ladder when either is exceeded, (c) applies the owner-first ladder when `memory_guard.read_level()` goes to warn/critical while this lease is held; release the lease and call `job_reservations.kick()` + `memory_guard.kick()` in a `finally`, covering normal exit, failure and kill alike (test 13, 16).
5. **`lib/job_reservations.py` (new)** — lease files under `~/.claude/reservations/<job>.json` (dir overridable via `MARVIN_RESERVATIONS_DIR`, mirroring `test_slot.DIR_ENV`); `committed()`/`committed_bytes()` (pid-reap, reusing `dispatch_concurrency.partition_alive`'s shape); `has_room(free=_READ, committed=_READ)` for the four generic gate call sites; `reserve(job, needs, free=_READ, committed=_READ)` for job-start leases (flock-guarded take, test 1); `release(job)`; escalation functions `background_priority(pid, on=True)` (`taskpolicy -b` / `renice`+`ionice`), `pause(pid)`/`resume(pid)` (SIGSTOP/SIGCONT); `status()` for the Health card (test shape per 9).
6. **`lib/memory_guard.py`** — add one optional parameter to `guard()`: `also: Callable[[], dict | None] = None`; when given and it returns not-ok at normal pressure, refuse/queue exactly as the warn/critical path already does, using `also()`'s own message. No other line of `check()`/`guard()` changes (test 15 is the regression gate).
7. **`lib/helper_tab.py:171`**, **`lib/ticket_pipeline.py:1151`**, **`lib/task_dispatch.py:306,486`** — pass `also=job_reservations.has_room` into the existing `memory_guard.guard(...)` calls (test 9).
8. **`lib/health_checks.py`** — add a `job_reservations.py status` probe line next to the existing `memory_guard.py status` one (~line 1270); `_parse_job_reservations()` + `reservations_card()` mirroring `_parse_memory_guard()`/`memory_pressure()` (lines 1338-1452).
9. **`lib/loops.py`** — lowest-priority: attach matching lease info from the same `health-status.json` field onto a loop entry's displayed row by job name, purely cosmetic, no change to closed/broken/stalled status logic.
10. **`lib/tests/conftest.py`** — add an autouse fixture blocking real `test_slot.free_memory` (and any real committed-bytes read) by default in tests, mirroring `_no_real_tmutil`/`_no_du_on_the_real_home`, so a test that forgets to inject fails loudly by name (test 15).
11. **Tests**: extend `lib/tests/test_job_report.py`, `test_memory_guard.py`, `test_health_checks.py`; add `test_job_needs.py`, `test_job_reservations.py`; extend `test_helper_tab.py`/`test_ticket_pipeline.py`/`test_task_dispatch.py` for the `also=` wiring — covering all 18 tests above before/alongside each implementation step.