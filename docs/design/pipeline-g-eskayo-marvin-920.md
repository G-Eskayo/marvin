## North-star fit

**Reuses before adding anything new:**
- `job_events.py`'s `_Run`/`status_of()` (lib/job_events.py:43-177) already derives "running too long with no update → crashed" from `started_at`/`finished_at` age, and `loops.py`'s `evaluate()` (lib/loops.py:196-223) already derives every loop's status fresh on each read, never storing it — the exact "no scanning timer, derive at read time" shape #920 asks for. The new per-run record's dead/stuck evaluation is a generalization of this existing pattern, not a new mechanism.
- `ticket_stages.record_stage()` (lib/ticket_stages.py:74) is already a per-ticket progress event with `run_id`, `machine`, `timestamp` — the pipeline builder's "progress" signal already exists; this ticket wires it into liveness evaluation instead of re-instrumenting.
- `health_checks.py`'s `_unknown()`/`guarded()` (lib/health_checks.py:58, 1740) and `classify_unreachable()`/`_tailscale_peer()` (lib/health_checks.py:1651-1680), plus `HealthDashboard.jsx`'s existing fallback-to-grey rendering for any severity not in `SEVERITY_COLOR` (dashboard/src/components/HealthDashboard.jsx:21-28,55) — "can't tell → grey, never red" already exists end-to-end for the unreachable-machine case. No new severity value needed.
- `project_tagger.write_state`'s and `job_events._Run._mutate`'s atomic tmp-then-rename-under-flock write — reused for the new per-run record file instead of inventing another persistence idiom.
- `running_tickets.py`'s command-line-matched liveness (not bare PID) — reused to avoid PID-reuse false positives.

**Simplest sufficient approach:** one small new module (`lib/worker_runs.py`) holding a per-run JSON record and a pure `evaluate()` function, fed by the progress signals each worker kind already half-produces, rather than a new timer/daemon or a new UI subsystem. The map/Work-half visuals (#853, #865) and the Vitals tab (#873/#878) are later build-order phases per `vitals-v5-2026-10-30.md`; this ticket only has to make the *data* honest (it's squarely "Honest data," phase 1 of that doc's build order) and feed the existing check/Loops consumption path.

**Where it spends/saves:** spends a little disk (small per-run JSON files, per machine, not synced — same convention as `~/.claude/logs/jobs` and `~/.claude/logs/ticket-stages`). Saves the 6 h (48 h unreachable) blind spot on dead claims today, and removes a standing `pgrep`-based poll (`_ticket_process_alive`) in favor of reading a record that's already being written.

**Capability, not passivity:** this is pure infrastructure truthfulness — it makes Gil's own glance at Vitals trustworthy sooner (seconds vs. hours) without doing any work *for* him; no automation of judgment is added here (fix levels/auto-restart are explicitly out of scope, per the plan doc's later "Fixes" phase, #874).

**Which machine:** no machine preference — this is a library + per-machine state convention; it runs wherever each worker already runs, by construction (records are never synced/cross-machine).

## Tests to write first

Pure, no-I/O tests against `worker_runs.evaluate()` (synthetic records/clock/fake `progress_check`), plus thin integration tests at each wiring point:

**From the acceptance criteria:**
1. Process recorded as running, PID no longer alive, record never `finish()`-ed → `dead`/red immediately (not gated by any elapsed-time threshold).
2. Process alive, `last_progress_at` stale → green until 15 min, amber at 15 min, red at 45 min (pipeline builder / chat helper limits).
3. `last_progress_at` stale past 15 min but `progress_check()` reports real activity (CPU/network/test markers) → stays green, deadline rearms, `resets_used` increments.
4. `progress_check()` falsely reports "busy" (CPU-busy, no real progress) twice → still green on resets 1 and 2; on the third limit hit → amber regardless of what `progress_check()` says ("busy but not advancing").
5. A chat-helper record whose child PID is killed → dead/red at once.
6. A spawned-agent record whose transcript process is killed → dead/red at once.
7. A pipeline-builder record on a host that `classify_unreachable`/Tailscale reports as `asleep` → grey (`unknown`/`asleep`), never red, regardless of elapsed age.

**From "How we'll try to break it":**
8. Two run records for the same repo+ticket started at once on one Mac (two overlapping dispatches) → each gets its own independent record/lock; neither's progress or finish overwrites the other; a slot-counter reading records sees both.
9. A worker's host goes unreachable mid-run (was green/amber, then unreachable) → flips to grey without first flashing red, and recovers correctly once reachable again.
10. `progress_check()` itself hangs → runs under a bounded timeout (reusing `health_checks.guarded()`'s thread-join-timeout shape); a hang is read as "no evidence of progress," never blocks or crashes the evaluating sweep.
11. `last_progress_at` in the future relative to `now` (clock skew) → age clamps to 0, never goes negative, never produces a spurious amber/red purely from skew.

**Misuse the section didn't name, required by ADR 0063:**
12. Malformed/truncated/wrong-shaped record JSON → `evaluate()`/the reader treats it as unreadable → `unknown`, never a crash, never a false green.
13. Record file missing entirely for a worker kind (instrumentation not wired yet on some path) → reported as "not measured," never silently absent, never counted green.
14. PID reuse: the recorded PID now belongs to an unrelated process → liveness check must match by command line (like `running_tickets._RUN`), not bare PID-exists.
15. `finish()` racing a concurrent `evaluate()` read on the same file → atomic write under flock; no partial/corrupt read ever observed.
16. Record directory/file not writable (permissions) → `start()`/`progress()`/`finish()` degrade silently, never raise into the worker's own run; absence of a record then reads as `unknown`, not `green`.
17. A crash skips `finish()` and the PID is also gone → resolves to dead/red via the PID-liveness check, never lingers as ambiguous "running" forever.
18. A worker in its third progress-check reset that is genuinely, legitimately still working → still goes amber per spec ("at most twice"), confirming the cap holds even against a true positive.
19. `--on-exit` command that hangs forever → bounded by a new timeout; the timeout firing must not change the helper's own recorded exit status (mirrors this file's existing "must never change the helper's result" invariant).
20. `launchctl list <label>` fails or the label doesn't exist → scheduled-job dead check reads `unknown`, never red, never crashes the sweep.
21. Regression guard: the new record path is asserted to live under the non-synced `~/.claude/logs` tree (never under `~/.agents` or `~/.claude` synced paths), so a stale copy on another Mac can never be read as this Mac's own worker state.

## Decisions
<!-- marvin:decisions -->
### busy-flag-rollout: How to roll out replacing the shared dispatch "busy" flag with per-task lock records?
- [ ] A: Switch `ticket_pipeline._local_busy()`/`_local_slots_used()` to read only the new per-task `worker_runs` records immediately; `dispatch-state.json`'s `busy` field stops being trusted for gating from this PR on.
- [ ] B: Run both in parallel for one release — gate dispatch on `_flag_busy() OR a live worker_runs record`, so a bug in the new path can only make dispatch more conservative (never double-dispatch), then remove the old flag in a fast follow-up once proven live.
- [ ] C: Leave the dispatch gate on the existing busy flag unchanged in this PR; add per-task `worker_runs` records only for health-check/visibility purposes here, and file a separate follow-up ticket to actually swap the dispatch gate later.

## Task List

1. `lib/worker_runs.py`: new module — per-run JSON record (atomic tmp+rename+flock write, reusing `job_events._Run._mutate`'s pattern), `start()`/`progress()`/`finish()`, and a pure `evaluate(record, now, progress_check=None)` implementing dead/stuck/progress-check-reset/clock-skew/asleep-short-circuit per the CONTEXT.md "Dead and stuck"/"Progress check" terms, with per-kind limits (builder/helper 15·45, spawned agent 10·30, scheduled job 3×·6× its own historical run length).
2. Wire pipeline builder: call `worker_runs.start()`/`finish()` around `run_ticket.py`'s execution, `worker_runs.progress()` at every existing `ticket_stages.record_stage()` call site, plus a dispatch-log growth-based `progress_check` fallback for in-stage activity (e.g. a long test run).
3. Wire chat helper: switch `helper_tab.run_helper()`'s command execution from blocking `subprocess.run` to `Popen` to capture a real child PID; call `worker_runs.start()`/`finish()` around it; `progress_check` reads pane transcript growth (via `wezterm_cli`) and child CPU%.
4. Wire spawned agent: locate the actual Agent/Task spawn site and its transcript path (confirm during implementation — not guessed here); call `worker_runs.start()`/`finish()`; `progress_check` = transcript file size/mtime growth.
5. Wire scheduled job: call `worker_runs.start()`/`progress()`/`finish()` from `job_events.job_run()`/`reported()` (every job already passes through one of these); add a `launchctl list <label>` exit-status reader for the "dead" determination; compute "usual run duration" from `job_events.read_runs()` history (median of passed runs; "not enough data" under 3 samples).
6. Replace the shared busy flag per the chosen Decision option: update `ticket_pipeline._local_busy()`/`_local_slots_used()` (lib/ticket_pipeline.py:729-759) to enumerate live pipeline-builder `worker_runs` records (PID-liveness by command line, not bare PID) instead of/alongside `pgrep` + `dispatch-state.json`'s `busy` flag; adjust `health_checks.check_dispatch_lock` accordingly.
7. Add a bounded `timeout=` to `helper_tab.run_helper()`'s `--on-exit` `subprocess.run` call, catching `TimeoutExpired` best-effort, matching the file's existing "must never change the helper's result" convention.
8. Add `health_checks.check_worker_liveness()`: lists live `worker_runs` records, calls `evaluate()` per record wrapped in the existing `guarded()` timeout helper, emits one `worker:<kind>:<run_id>` result per worker; register it in the check specs list (lib/health_checks.py:1910+).
9. Write the tests listed above: pure unit tests for `worker_runs.evaluate()` (all 21 cases), plus integration tests for each wiring point (steps 2-7) and for `check_worker_liveness()`'s timeout/guard behavior.