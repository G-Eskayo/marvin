## North-star fit

**Reuses before adding anything new:**
- `lib/dispatch_concurrency.py` (`_pid_alive`, `partition_alive`, `slots_in_use`, `TASKS_DIR` per-task JSON records) — the "one lock record per task, replacing the shared busy flag" the issue asks for **already exists**; `dispatch-state.json`'s "busy" flag is already a derived summary (`refresh_dispatch_state_summary`), not the real lock. `lib/ticket_pipeline.py`'s `_flag_busy()`/`_local_busy()` (lines 729-748) are the only callers still trusting the legacy summary over the per-task records, and that mismatch is the exact mechanism behind the ticket's own "two runs at once on one Mac" break-it case (`_local_busy()`'s docstring already names the bug).
- `lib/ticket_stages.py::record_stage` — already fires on every pipeline stage change and already nudges the map (`work_nudge.nudge()`); this *is* "the stage changed" progress signal, just not yet wired to a worker record's `last_progress_at`.
- `lib/job_events.py::status_of` — already computes running/crashed from a single fixed `CRASHED_AFTER_S`; already used by both plain background jobs *and* WezTerm helper tabs (`helper_tab.py:94` runs inside `job_events.job_run`), so generalizing this one function's threshold covers the "chat helper" (15/45) worker kind with no new plumbing.
- `lib/chat_helpers.py::state_of` — already computes a single-tier stale/running split from transcript mtime; this is the existing per-run record for "spawned agent," just missing the amber/red split and red-not-just-stale labeling.
- `lib/health_checks.py::_parse_job_exits` + the existing `launchctl list` scrape (`label:pid:status`) — already "reads launchd's own exit status," satisfying that bullet; nothing new needed for scheduled jobs' exit status, only the stuck/amber-red layer on top.
- `lib/health_checks.py::classify_unreachable` / `check_machine_reachability` — already the "asleep vs really down vs unknown" signal; reused as the grey/"can't tell" gate instead of inventing a second reachability check.
- `lib/stamped.py` — already solves "age computed on the reader's own clock, never trusting a remote wall-clock directly," which is the existing, tested answer to the ticket's "clock skew between Macs" attack.

**New code, and why:** no existing module owns the cross-cutting dead/stuck/progress-check *decision* — each worker kind's file only knows its own signal. One small new pure module, `lib/worker_watch.py`, holds that one decision function and the four kinds' limits, so every call site asks the same question the same way instead of four divergent ad hoc staleness checks (which is the bug today: four different timeouts, none of them amber+red, none of them distinguishing dead from stuck).

**Simplest sufficient approach:** `worker_watch.verdict()` is a pure function over a small snapshot (kind, idle seconds, liveness, reachability, progress-check outcome, reset count) — no I/O, no timers. Colors are computed lazily whenever something already reads a worker's record (a dashboard poll, a health-check pass), matching how `job_events`/`chat_helpers`/`health_checks` already work and MARVIN's existing trigger-based-not-polling convention — no new scanning daemon, no new scheduler.

**Where it spends/saves:** spends a little disk/CPU (one extra field write per stage event, one extra `ps`/`kill -0` probe only when a worker is already at its amber limit — never on every poll). Saves: eliminates the 6h/48h dead-claim blind spot and the "no signal at all" blind spot for helper tabs and spawned agents, which is wasted machine time (a dead run holding a slot for hours) and wasted human attention (Gil discovering a stuck run by hand).

**Phone-OS direction:** more general and reliable worker accounting is a precondition for Vitals ever being trustworthy enough to be the one place Gil checks instead of SSHing in — directly serves north star 2/3.

**More capable, not more passive:** this is pure monitoring/plumbing; it removes toil (manually noticing a dead run) without removing any judgment Gil exercises — it only shows him real state sooner.

**Known limitation, stated plainly, not worked around:** "spawned agent" (chat_helpers.py) and the helper-tab's wrapper process have no OS PID captured today, so a *killed* one cannot be flagged dead "within one event" the way a pipeline builder (which does have a recorded PID) can — only the elapsed-time amber/red rule applies to the kinds without a PID. The acceptance criteria text matches this: "within one event" is stated only for "a builder's process"; the helper-tab/spawned-agent criterion says only "show," which the time-based rule satisfies (they will go red at their kind's red limit, not silently forever). I did not add new PID plumbing for spawned agents to force instant detection — Claude Code's current `SubagentStart` hook payload carries no PID, and guessing at a `pgrep` pattern against agent internals is exactly the kind of fragile, unverifiable mechanism a reviewer would flag.

## Tests (written first)

All new pure logic in `lib/tests/test_worker_watch.py`; wiring changes get assertions added to the existing suites for the files they touch.

**From "How we'll try to break it":**
1. Two runs at once on one Mac — `dispatch_concurrency.slots_in_use` returns both task records independently; a `last_progress_at` touch keyed by `(task_id)` for one never touches the other's record (two concurrent `TASKS_DIR` files, update one, assert the other unchanged).
2. A worker whose host is unreachable mid-run — `verdict()` returns grey once `reachable` flips false, even though `idle` is past red; and the reverse (grey while asleep, then correctly amber/red once reachable again and still over its limit).
3. The progress check itself hangs — the injected `progress_check` callable times out/raises; `worker_watch` never lets that exception propagate and never grants a free reset from it (a hung check is treated as "didn't confirm busy," not as "confirmed busy").
4. Clock skew between Macs — a record whose `last_progress_at` is in the future relative to the reader's `now` (producer's clock ahead) is clamped to zero idle (green), not a crash or a negative-number green-by-accident that later wraps red; mirrors `stamped.from_data`'s `future` handling.

**Misuse the section didn't list, added:**
5. Bad/empty/huge/malformed record: missing `last_progress_at`, missing `pid`, corrupt JSON, `last_progress_at="not-a-date"`, `pid=0`/negative — every case returns a safe verdict (never raises), falling back to `started_at` or "no probe" rather than crashing the whole health-check pass.
6. Each dependency failing: `_pid_alive` raising/`OSError` (process check fails) → not a crash, treated as "no probe" not "confirmed dead"; `classify_unreachable`/Tailscale unreadable → grey, not red, not green.
7. Repeats/concurrency: two near-simultaneous reads that both land on the same amber boundary and both try to grant a progress-check reset must not push `progress_resets` past 2 (the write-back is locked, reusing the `fcntl.flock` pattern already in `job_events._Run._mutate`/`chat_helpers._lock`).
8. Wrong machine/permissions: a task record whose `machine` is a *different* host must never be checked with a bare local `os.kill(pid, 0)` (PIDs are host-local; two machines can coincidentally share a PID number) — must route to the remote ssh-based check or report "no probe," never a false "dead."
9. Stale state: a task record whose process already died but whose exit trap never ran (disk full, SIGKILL mid-cleanup) is reported dead *once* before `dispatch_concurrency`'s existing `slots_in_use` reaps it — "red within one event" must not mean "silently vanished before anyone saw it."
10. A person's mistake: Gil hand-edits/deletes a worker record file mid-run — missing file, truncated file, directory instead of file — never crashes the read path.
11. Scheduled job with no run history yet (`usual_run_s` unknown) — falls back to the existing fixed dispatch-lock minutes (`health_checks.MAX_DISPATCH_MINUTES_YELLOW/RED`, 45/120) as the "not enough data yet" baseline, never a divide-by-zero or an instant red.

**Acceptance-criteria tests (behavioral, one per bullet):**
12. Killing a builder's process (pid gone, task record still present) → red on the very next read, not gated by any 6h/48h window.
13. Builder hung, pid alive, no progress signal → green under 15 min idle, amber at 15, red at 45.
14. A 12-minute span with no stage-change/log-growth signal but under the amber threshold → green (confirms the base time rule, guards against a bug that treats "no stage event" as instant-stuck).
15. A CPU-busy loop with no real progress: 1st and 2nd time it reaches a limit with `busy_signal=True` → green + reset count increments (cap 2); the 3rd time → amber ("busy but not advancing"), never silently green again and never escalated past amber while still busy.
16. A killed helper tab (its `job_events` record stuck "running" past 45 min, no exit ever recorded) and a killed spawned agent (`chat_helpers` record stale past 30 min) both surface as red, not merely "stale"/invisible.
17. A laptop builder whose Mac sleeps → `classify_unreachable` returns "asleep" → grey, never red, however long it's been idle.

## Decisions

<!-- marvin:decisions -->
### busy-signal: What counts as "really working" for the progress check (CPU, network, or both)?
- [ ] A: CPU% only (`ps -o %cpu=`) — simplest, matches the literal "CPU use" example, but a worker legitimately blocked on a slow network call (e.g. waiting on `gh`/an API) with near-0% CPU could be wrongly judged "not busy" and pushed to red early.
- [ ] B: CPU% or an open outbound connection for the worker's PID (`lsof -i -p <pid>` / `nettop`) — matches "network" too, catches the network-bound case, costs one extra subprocess call per progress check (only run at the amber/red boundary, not on every poll).

## Task List

1. `lib/worker_watch.py` (new): `WorkerSnapshot` dataclass (`kind`, `idle_s`, `alive: bool | None`, `reachable: bool`, `progress_resets: int`, `busy_signal: bool | None`), `KIND_LIMITS` for `pipeline_builder`/`chat_helper` (15/45 min) and `spawned_agent` (10/30 min), `scheduled_job_limits(usual_run_s)` (3x/6x, with the 45/120-min fallback when `usual_run_s` is `None`), and `verdict(snapshot, now_grants_reset=False) -> (color, reason, grant_reset: bool)`. Pure, no I/O.
2. `lib/tests/test_worker_watch.py`: tests 1-17 above (the pure ones; wiring-dependent ones split into each file's own test module per item 3-8 below).
3. `lib/dispatch_concurrency.py`: add `last_progress_at` to new task records (set equal to `started_at`) and a locked `touch_progress(task_id, now=None, tasks_dir=None)` read-modify-write helper (mirrors the `fcntl.flock` pattern already in `job_events._Run._mutate`); extend `slots_in_use`/add a `dead_records()` (or extend `partition_alive`'s return) so a dead-but-unreaped record is reportable once before `_reap` removes it. Remote liveness: add `is_alive_remote(host, pid)` (ssh `kill -0`, reusing `SSH_OPTS`/the existing ssh call pattern in `task_dispatch.py`), and make the machine-vs-local check explicit wherever a record's liveness is evaluated (test 8).
4. `lib/ticket_stages.py::record_stage`: after writing the stage event, locate the matching `TASKS_DIR` record (by `ticket`+`repo`) and call `dispatch_concurrency.touch_progress`; failures are swallowed (a stage write must never fail on this).
5. `lib/ticket_pipeline.py`: replace `_flag_busy()`/`_local_busy()`'s reliance on `dispatch-state.json` with a check against `dispatch_concurrency.slots_in_use()` (the real per-task records), fixing the "two runs at once" staleness bug the current docstring already names; keep `dispatch-state.json` only as the derived summary it already is.
6. `lib/job_events.py::status_of`: replace the fixed `CRASHED_AFTER_S` with a call into `worker_watch.verdict()` using `kind="chat_helper"` for jobs whose name starts with `helper-` (WezTerm tabs) and keep a scheduled-job path that computes `usual_run_s` from the same doc's own `runs` history (mean/median of completed runs) for everything else; returns `running | amber | red | idle | failed | blocked` (red replaces "crashed").
7. `lib/chat_helpers.py::state_of`: replace the single `STALE_S` check with `worker_watch.verdict()` using `kind="spawned_agent"` (10/30 min) and `alive=None` (no PID probe); return `running | amber | red | passed | failed` (red replaces "stale").
8. `lib/health_checks.py`: add a card (or extend `check_dispatch_lock`/a new `check_workers`) that reads dead/amber/red task records via `dispatch_concurrency` + `job_events` + `chat_helpers` and surfaces them, gating grey via `classify_unreachable`/`check_machine_reachability` for the host-unreachable case (test 2, 17); wire the Decisions choice (CPU-only vs CPU+network) into the progress-check probe this card calls at the amber/red boundary.
9. `lib/helper_tab.py::run_helper`: add a bounded timeout to the `--on-exit` `subprocess.run` call (the "timeout on `--on-exit`" bullet); a timed-out `on_exit` logs and continues, never changes the helper's own exit code or blocks the tab from ever finishing.
10. Run the full Python suite (`lib/tests/`) plus any touched dashboard JS tests before raising the PR, per the full-suites-before-merge rule.