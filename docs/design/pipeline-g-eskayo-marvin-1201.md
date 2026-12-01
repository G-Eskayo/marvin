## North-star fit

**Reuses, before adding anything:**
- `lib/job_report.py:run()` — already the single choke point every scheduled job passes through (confirmed via `lib/job_units.py:argv()`, which wraps every non-`reports_itself`, non-`keep_alive` job in `job_report.py <job> -- <command>`). This is where acquire/release hooks in.
- `lib/memory_guard.py:guard()`/`drain()`/`kick()`/`watch()` — the existing refuse-queue-notify-resume-on-event machinery (no timer, no polling) that already backs `merge_pending()`. A lease conflict becomes a second gate of the exact same shape, not a new queue.
- `lib/dispatch_concurrency.py:partition_alive()`/`_pid_alive()`/`_reap()` — the existing PID-liveness reaping pattern (used for ticket-dispatch task records); reused as-is for reaping dead leases, per the ticket's own "pid check, as `dispatch_concurrency` does."
- `lib/test_slot.py:free_memory()` — the existing cross-platform (`vm_stat` / `/proc/meminfo`) free-memory reader; reused for the lease-conflict check instead of writing a third copy of that parsing.
- `lib/job_events.py:_Run`/`job_run()` — extended (not replaced) with a `metrics()` setter so peak memory/CPU/wall time ride the same one-file-per-job record `job_report.py` already writes.
- `lib/box_build.py:Sampler` — the existing peak-memory-polling-thread pattern, adapted for the in-run overrun watchdog (there's no OS notification for "child RSS crossed a threshold," so a bounded poll is the same tradeoff `Sampler` already makes).
- `lib/health_checks.py:memory_pressure()` + the `~line 1269` sweep snippet — the existing "job's own `status` JSON → parsed into a Health/Vitals card" pattern, reused for the new leases card.
- `lib/notify.py:notify()` and `lib/error_log.py:record()` — existing "tell once" / "log once" paths, reused for overrun and corrupt-lease notices.

**Simplest sufficient approach:** one new module (`lib/job_reservation.py`) holds lease lifecycle, needs-estimation, and the pause ladder; every other file gets a small, additive hook at its existing call site. No new queue, no new notification channel, no new per-platform memory reader.

**Where it spends/saves:** spends a little — a 20–30 s poll thread per *running* leased job, only while that job runs, and one `fcntl`-guarded file read on every `acquire()`. Saves by preventing the exact failure this ticket exists to stop: a clogged Mini/laptop forcing a restart (10-30, 11-09), which costs far more (lost sessions, cold caches, a person's time) than a few bytes of bookkeeping.

**Capability:** this is infrastructure the owner never touches directly; the test is whether a job stays invisible when it fits and visible (as "sbir-monitor holds 300 MB until 09:41," never silently killed) when it doesn't. It raises reliability, not the owner's own workload.

**Real dependency gap found, not guessed:** the ticket says it's "blocked by #1198's headroom reading" and marks that "now ready." I read #1198 and the current code: #1198 is still **open**, and neither `headroom()`/`place()` nor a PreToolUse session hook exist anywhere in `lib/` — only its north-star documentation PR (#1199) merged. The prior automated attempt on this ticket ended "mixed" after 3 iterations, which is consistent with trying to wire against a `place()` that isn't there. I'm not blocking on this: the lease/queue mechanics below are self-sufficient (they use `test_slot.free_memory()` directly, not #1198's headroom), and the one place the ticket names `place()` (rung 2 of the owner-first ladder) gets a soft, defensive call that is a guaranteed no-op today and a one-line wire-up once #1198 ships. This is stated here rather than worked around silently.

**Scoping call I'm making (headless, per instructions):** the "owner-first" ladder's trigger — "the owner's own work (a chat session, Xcode) needs room" — is detected by #1198's not-yet-built PreToolUse hook, not by anything in #1201's own files. I will build and unit-test the three rungs and their in-order undo as a standalone, callable state machine (driven by injected fakes), satisfying the literal, tested acceptance criterion ("nothing is ever killed... per the Decisions (test)") and Gil's comment ("tests: one per rung, plus the full ladder undone in order"). I will not fabricate #1198's interactive-session detection to call it — that would duplicate work #1198 already owns and risks drifting from whatever `place()` ends up looking like.

No open Decisions remain to raise: the ticket's three (`needs-source`, `owner-first`, `overrun`) are already answered in the issue comments (2026-11-09), and this plan follows them exactly.

## Tests first

**From "How we'll try to break it":**
1. Two jobs due the same minute, each fits alone but not together → the second waits; both leases taken under one lock (no double-booking from a race).
2. A job's history is one huge outlier run → needs uses p95 across several runs, capped at the machine's ceiling, not the outlier.
3. Clock jump / sleep mid-lease → a stale lease from before sleep is reaped by **PID**, not by trusting `expires` across the jump.
4. A corrupt/hand-edited lease file → ignored and reported (`error_log`), and it never blocks reading or granting any *other* job's lease.
5. A keep-alive service (no runs) → never wrapped with a reservation at all (confirm `job_units.argv()`'s existing exclusion holds); its live memory counting toward headroom is explicitly out of scope (needs #1198's `headroom()`).
6. The box (Linux) vs. the Macs → `ru_maxrss` normalized (KB→bytes on Linux, bytes as-is on macOS); priority-drop uses `renice`/`ionice` on Linux, `taskpolicy -b` on macOS (`host_os.os_name()`).

**From the acceptance criteria:**
7. A run's record carries peak memory, CPU time, wall time; `needs_for()` derives memory/cores/duration from several such records.
8. With no room, `job_report.py` hands the re-invocation to `memory_guard.guard()`; it waits there and starts only on `drain()`/`kick()` — assert no `time.sleep`/poll loop is involved.
9. While a lease is live, `memory_guard.guard()` (as called by `helper_tab.py`, `task_dispatch.py`, `ticket_pipeline.py`) refuses and queues a conflicting start, citing the lease, nothing stopped.
10. A crashed job's lease (dead PID) is reaped on the next read, and its memory counts as free again.
11. Overrun (past lease time or memory) only drops priority, never kills; the owner-first ladder only drops priority → tries placement → pauses (SIGSTOP/SIGCONT), never kills — one test per rung, plus one test that every rung applied is undone in exact reverse order once room returns.

**Misuse this section didn't name:**
12. Bad/empty/malformed job name to `needs_for()`/`acquire()` → rejected the same way `job_report.JOB_RE` already rejects one.
13. `~/.claude/reservations` unwritable or missing (dependency failing) → `acquire()` fails open to "no room" (queues), never raises into the job it's guarding.
14. `test_slot.free_memory()` returns `None` (unreadable) → the lease-conflict gate never blocks (fail open, same rule as the disk pre-flight and `merge_pending()`).
15. The same job's schedule fires again while a run is still active (repeat/overlap) → the second run's `acquire()` for the same job name waits rather than silently overwriting the first's lease file.

Verify fails when code changes without one of these tests changing.

## Task List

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