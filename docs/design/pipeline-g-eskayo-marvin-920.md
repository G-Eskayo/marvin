## North-star fit

**Reuses, before adding anything new:**
- `lib/dispatch_concurrency.py`'s per-task records (`TASKS_DIR/<task_id>.json`, carrying `pid`/`machine`/`ticket`/`repo`/`started_at`) — built by **#193** (ADR 0052) specifically to replace the shared busy flag. The issue's "one lock record per task, replacing the shared busy flag" bullet is **already built**; this ticket finishes wiring it (ticket_pipeline.py's `_flag_busy`/`_local_busy` still bypass it) and extends the record with the fields dead/stuck classification needs (`resets_used`, last-progress).
- `lib/dispatch_concurrency.partition_alive`/`_pid_alive`/`_reap` (`dispatch_concurrency.py:286-329`) for true PID-death detection — today `_reap` deletes a dead record with **no signal anywhere**; this is the exact "killing a process only shows up after 6h" gap, fixed by making `_reap` emit one `ticket_stages.record_stage(..., status="failed")` call per reaped PID instead of vanishing silently.
- `lib/ticket_stages.py`'s stage-event timestamps as the builder's existing "progress" signal (`record_stage`/`read_stages`) — no new storage for builder progress.
- `lib/chat_helpers.py` (`state_of`, `chat_helpers.py:191-208`) as the existing per-run record for **spawned agents** (hook-driven, already has transcript-growth staleness, just flat 15 min with no amber/red tiers or progress-check resets).
- `lib/job_events.py` (`job_run`, `status_of`, `job_events.py:43-178`) as the existing per-run record for **scheduled jobs**, and (after adding a `pid` field) for **chat helper tabs** too, via `lib/helper_tab.py:82-123`'s `run_helper`.
- `lib/wezterm_cli.py`'s `Wezterm.get_text(pane)` (`wezterm_cli.py:188-189`) as the chat-helper-tab progress/liveness probe (pane output growing = progress), so no new instrumentation is needed for WezTerm panes.
- `lib/health_checks.py`'s existing `_result`/`_unknown` check pattern and `brain-map/scripts/work_view.py`'s existing worker-rendering tree (`builder_workers`/`helper_workers`/`job_workers`) as the two places these severities surface — both already exist and both currently fake the dead/stuck distinction with flat time thresholds (`BUILDER_DEAD_S`, `JOB_CRASHED_S`, `chat_helpers.STALE_S`) and no amber tier at all.

**Why this is the simplest sufficient approach:** the only genuinely new code is one small pure module (`lib/worker_vitals.py`) holding the amber/red limits table and the dead/stuck/progress-check/can't-tell state machine from CONTEXT.md's "Dead and stuck"/"Progress check" entries (`CONTEXT.md:588-594`). Every other change is wiring that module into stores that already exist, not new storage — four almost-identical ad hoc staleness checks collapse into one tested function (north star 1: minimise, one function many call).

**Where it spends/saves:** spends a little: the progress-check probe (`ps`/`wezterm get-text`/`launchctl list`) is a cheap local subprocess call, only run when a worker is already at its limit, not on a timer (CONTEXT.md: "Each progress event rearms a one-shot deadline. No scanning timer" — severity is computed lazily when something reads it, e.g. the hourly pipeline scan or a Health/dashboard refresh, never a new background poller). Saves: removes the double/triple liveness checks in `ticket_pipeline.py:729-759` (`_flag_busy`, `_ticket_process_alive`, `_local_slots_used` each re-derive liveness their own way) down to one read of `dispatch_concurrency.slots_in_use()`.

**User capability:** this is infrastructure (nobody watches a builder by hand to notice it died) — it makes a hang visible in minutes instead of up to 6h, so Gil spends less time diagnosing "why did this ticket just sit there" and more time on real review. Nothing here takes over a judgment call a person was making.

---

## Current state (read before designing)

| Worker kind | Existing per-run record | Existing (inadequate) staleness check |
|---|---|---|
| Pipeline builder | `dispatch_concurrency.TASKS_DIR/<task_id>.json` (pid, machine, ticket, repo, started_at) + `ticket_stages.py` stage events | `work_view.BUILDER_DEAD_S` = flat 30 min no-stage-change; `health_checks.check_dispatch_lock` = single shared flag, 45/120 min, no per-ticket view |
| Chat helper (WezTerm tab) | `job_events.py` job log, **no PID recorded today** | none — `run_helper` blocks on `subprocess.run`, no mid-run signal at all |
| Spawned agent | `chat_helpers.py` hook-driven per-agent log (transcript path, no PID) | `chat_helpers.state_of`: flat `STALE_S` = 15 min, no amber tier, no progress-check |
| Scheduled job | `job_events.py` job log (no PID, no "usual duration" baseline) | `work_view.JOB_CRASHED_S` = flat 30 min; `cron_health.check_job` only scans log text, never reads `launchctl`'s own exit status |

Shared busy flag still in use: `ticket_pipeline._flag_busy`/`_local_busy`/`_ticket_process_alive`/`_local_slots_used` (`ticket_pipeline.py:729-759`) read `task_dispatch._read_local_dispatch_state()`'s single boolean and `pgrep`, **not** the per-task records #193 already built — the exact race the issue's "two runs at once" break-it case targets.

Root cause of "6h" in the issue body: a `SIGKILL`'d builder can't run its bash `EXIT` trap (`task_dispatch.py:408-415`), so its task record is orphaned; `dispatch_concurrency._reap` (`:323-329`) finds it on the next read and **silently unlinks it** — nothing turns red. The only thing that currently notices is `ticket_agents.stale_claims` (`ticket_agents.py:137-176`) releasing the claim after `DEAD_CLAIM_HOURS = 6`.

---

## Decisions
<!-- marvin:decisions -->
### probe: Spawned-agent progress-check probe, with no OS PID available
A Claude Code subagent (chat_helpers.py's "spawned agent") has no OS PID this script can read — only its transcript file. The "progress check" (CPU/network probe at the limit, up to 2 resets before amber) can't be done the same way as for a builder or a WezTerm pane.
- [ ] A: No probe for spawned agents — treat the 10/30 min limits as hard (transcript growth is the only progress signal; no extra reset grace at the limit). Simplest; may show amber a little early on a genuinely-thinking-but-quiet agent.
- [ ] B: Use transcript mtime as the probe signal too (re-check it a few seconds apart at the limit; if it moved even slightly, count as one of the 2 resets). Matches the builder/chat-helper-tab mechanism's shape, but a quiet-but-alive agent (no output for a bit) still can't be told apart from a hung one.

### scope: Dashboard/map rendering of the new amber/grey states
`brain-map/scripts/work_view.py`'s `worker_node()` only ever emits `state: running|failed` today; nothing on the dashboard or the live map currently renders an amber or grey worker. This ticket's acceptance criteria are satisfied by the backend classification alone (Health results, `work.json`'s new field), testable without touching the map's rendering/CSS.
- [ ] A: This ticket only changes the data (`work_view.py` emits the richer state; Health gets a new check); the map/dashboard's visual treatment of amber/grey workers is a separate follow-up ticket.
- [ ] B: This ticket also updates the live-map front end to color amber/grey workers distinctly, so "shows" means visibly on the map, not just in the data.

### event: A reset ("still working, checked") as its own ticket_stages event
Builder progress today is purely stage transitions. A progress-check reset (probe said busy, limit pushed back without a real stage change) needs to be visible to whoever reads the ticket's timeline later, or a reset looks identical to a real stage change.
- [ ] A: Record it as a new `ticket_stages` event (`stage="checked-in"`, `status="started"`, no new VALID_STAGES entry needed if detail text carries it) so a ticket's timeline shows exactly when and how many times it was reset.
- [ ] B: Keep resets purely in the task record (`resets_used` field) with no stage-timeline entry — cheaper, but a ticket's history can't later explain why it took an extra 30 min.

---

## Tests to write first

One per "How we'll try to break it" case, plus the standard misuse sweep, all against `lib/worker_vitals.py`'s pure `severity()` (and, where a probe/record-write is involved, the real collaborator — a real `ps`/temp task-record file/temp job-log file — never a mock of the state machine's own rules):

1. **Two runs at once on one Mac** — `dispatch_concurrency.slots_in_use()` with two real task-record files for different `task_id`s, same `machine`, both PIDs alive: both appear, and killing one (unlinking nothing, just making its PID not exist) never flips the other to idle. Regression test for the `ticket_pipeline._local_busy`/`_local_slots_used` migration onto `dispatch_concurrency.slots_in_use()`.
2. **A worker whose host is unreachable mid-run** — `dispatch_concurrency.slots_in_use_remote` given a `run` stub that returns `returncode=1`/raises → `None`; `worker_vitals.severity(..., reachable=None)` → `"grey"`, never `"red"`, regardless of `dead`/`age_s` passed alongside.
3. **The progress check itself hangs** — probe helper (`ps`/`launchctl`/`get_text` wrapper) given a `run` stub that blocks past its own timeout/raises `TimeoutExpired` → returns "can't tell" promptly (no real subprocess wait), and `severity()`'s caller does not grant a reset and does not crash.
4. **Clock skew between Macs** — `severity()` given `age_s` computed from a `last_progress_at` that is *after* local `now` (remote ahead): age clamps to ≥0, never raises, never reports red from a negative/overflowed duration; and a wildly-in-the-past timestamp (bad clock) doesn't crash isoformat parsing in the caller that computes `age_s`.
5. **Killing a builder's process → red within one event** — real temp task-record file with a real spawned-then-killed child PID; `dispatch_concurrency.slots_in_use()`'s reap path emits the new `ticket_stages.record_stage(status="failed", detail="…ended without finishing…")` call; `worker_vitals.severity(dead=True)` → `"red"` regardless of elapsed time (no 6h wait, no `DEAD_CLAIM_HOURS` dependency).
6. **A builder hung with its process alive → amber at 15, red at 45** — `severity("builder", dead=False, reachable=True, age_s=X, resets_used=0)`: boundary tests at 899/900/2699/2700 seconds.
7. **A builder in a 12-min test run is not amber** — the stateful reset wrapper, given a probe stub reporting "busy" at the 15-min mark, pushes `last_progress_at` forward and returns green with `resets_used=1`; a second read at 12 real-elapsed minutes after the reset is still green.
8. **A CPU-busy loop with no progress goes amber on the third limit** — three successive calls to the reset wrapper, probe always "busy": 1st and 2nd reset (green, `resets_used` 1 then 2); 3rd returns amber ("busy but not advancing") even though the probe still says busy, and does not grant a third reset.
9. **A killed helper tab and a killed spawned agent both show** — `helper_tab.run_helper` (switched to `Popen`) with a PID that's then killed before exit: the job-log's `status_of()`/new severity read reports `"red"`/dead; `chat_helpers.state_of`'s transcript-stale path reports stuck/dead per the Decision above, both consumed the same way by `work_view.py`.
10. **A laptop builder whose Mac sleeps → grey, not red** — same as case 2, specifically through the remote builder path (`slots_in_use_remote` unreachable) feeding `work_view.builder_workers`/the new Health check.

Standard misuse sweep (adds to the above, not a repeat):
- Malformed/truncated task-record JSON, job-log JSON, or ticket-stages file → read path treats as unreadable, never crashes a Health sweep, never reports green.
- Empty `ticket_stages` events list for a ticket with a live task record → falls back to the record's own `started_at` as last-progress, never `IndexError`.
- Corrupted/huge `resets_used` (e.g. negative or `9999`) → treated as "≥2, capped," never an overflow or a negative-grace bug.
- `ps` / `launchctl` / `wezterm` binary missing or erroring → probe returns "can't tell" (not "busy"), caller never grants a free reset from a failed probe.
- Two near-simultaneous reads both trying to grant a reset on the same record (concurrency) → the existing `fcntl`-locked read-modify-write (reused from `job_events.py`/`chat_helpers.py`/`ticket_stages.py`'s own patterns) prevents a double-increment of `resets_used`.
- Reused PID (OS reassigns a dead worker's old PID to an unrelated new process before the next read) → records are keyed by `task_id`/`agent_id`, and liveness is checked for the record's own PID at read time, so a PID-reuse coincidence after the record was already reaped can't resurrect a stale "alive" verdict — explicit test with a fake `is_alive` that would wrongly say yes for a reused PID, asserting the record was already gone by then.
- A person manually deletes/edits a task-record or job-log file mid-read → `FileNotFoundError`/partial-JSON mid-read tolerated, no crash.
- Unwritable log directory (permissions, disk full) on a reset-write → best-effort, matches the existing `except Exception: pass` style already used throughout these files, severity read still returns its pre-write-attempt classification rather than erroring.

---

## Task List

1. `lib/worker_vitals.py` (new): `LIMITS` table (builder 15/45, chat_helper 15/45, spawned_agent 10/30, scheduled_job ×3/×6-of-usual), pure `severity(kind, *, dead, reachable, age_s, resets_used, usual_s=None) -> dict(severity, why)` implementing dead→red, reachable-False/None→grey, resets_used≥2→amber-capped, else amber/red by age; `pid_busy(pid, run=subprocess.run)` (timeout-bounded `ps -o %cpu=`) and `pane_progressed(wezterm, pane, prev_text, run=...)` probes, both returning `None` ("can't tell") on any failure/timeout, never raising.
2. `lib/dispatch_concurrency.py`: add `resets_used` (default 0) to the task-record schema; change `_reap` to call `ticket_stages.record_stage(int(rec["ticket"]), stage=<last-known>, status="failed", detail="builder process ended without finishing", repo=rec.get("repo"))` for each dead record carrying a `ticket` field, before unlinking; add `progress_check(task_id, tasks_dir=...)` using `worker_vitals.severity` + `pid_busy` + `ticket_stages.read_stages`'s latest event as last-progress, writing back `resets_used`/a resync via the existing locked read-modify-write shape.
3. `lib/ticket_pipeline.py`: replace `_flag_busy`/`_ticket_process_alive`/`_local_busy`/`_local_slots_used` (`:729-759`) with calls into `dispatch_concurrency.slots_in_use()`, removing the shared-flag/`pgrep` fallbacks now that per-task records are authoritative.
4. `lib/job_events.py`: add `pid` to `_Run.record` + a `run.pid(n)` setter (mirrors `run.step`); add `median_duration(doc)` over stored `runs` for the scheduled-job "usual run" baseline; keep `status_of()` as a thin wrapper delegating to `worker_vitals.severity`.
5. `lib/helper_tab.py`: switch `run_helper`'s `subprocess.run(command, env=env)` to `Popen`, record the real PID via `run.pid(...)` immediately, `proc.wait()`; add `timeout=` to the `--on-exit` `subprocess.run(["zsh", "-c", on_exit], ...)` call (`:121`), handling the timeout case as a logged, non-fatal failure of the exit hook only.
6. `lib/chat_helpers.py`: `state_of` becomes a thin wrapper over `worker_vitals.severity("spawned_agent", ...)` using transcript mtime as last-progress; apply the Decision above for the progress-check path.
7. `lib/cron_health.py` / `lib/health_checks.py`: add a `launchctl list <label>` read (parsing `PID`/`LastExitStatus`) for jobs from `discover_launchd_jobs()`, feeding a real dead/running signal instead of relying solely on log-text scanning.
8. `lib/health_checks.py`: new `check_worker_health()` (alongside the existing `check_dispatch_lock`/`check_parallel_dispatch`) iterating live records from each kind's source and reporting one `_result`/`_unknown` per worker via `worker_vitals.severity`; retire or fold `check_dispatch_lock`'s shared-flag-based logic once per-task records cover the same ground.
9. `brain-map/scripts/work_view.py`: replace `BUILDER_DEAD_S`/`JOB_CRASHED_S`/`chat_helpers.STALE_S`-based flat checks in `builder_workers`/`helper_workers`/`job_workers` with `worker_vitals.severity`, adding the amber/grey states to each worker's emitted `state` (per the `scope` Decision above, data only in this slice unless Decision B is chosen).
10. Write all tests from the list above alongside each change (red/green per file, not after the fact).