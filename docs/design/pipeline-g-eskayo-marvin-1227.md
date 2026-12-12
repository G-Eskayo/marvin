## North-star fit

**Reuses before adding anything new:**
- `lib/machine_resources.py` (`_resource_sample_script()`, `parse_resources()`, `sample_now()`) — the existing no-root, no-psutil shell-command sampler for CPU/mem/swap/GPU/disk (built for #130/#909, which are both still open). This is the sampler the system panes need; I extend it rather than writing a second one.
- `lib/memory_guard.py`'s `PressureSource` (libdispatch `DISPATCH_SOURCE_TYPE_MEMORYPRESSURE`) — the exact "macOS sends this event" trigger mechanism the sampling Decision (A) asks for. I reuse this class/pattern for the collector's memory-pressure trigger instead of inventing a new one.
- `lib/stamped.py` (`stamp()/write()/read()/describe()`) — the already-closed (#1223) "last known plus age, never live" envelope. This is exactly the rule the ticket's break-list demands for an asleep/unreachable machine's process table; I stamp every sample file with it rather than writing new staleness logic.
- `lib/history_store.py` + ADR 0080 (`~/.agents/var/marvin.db`, one store per Mac) — the flight recorder's home. I add tables to this store rather than opening a parallel database.
- `lib/helper_tab.py`'s `MARVIN_HELPER_TAB=1` env-tagging convention — extended into a general `MARVIN_WORK_UNIT` tag, the same mechanism, so grouping needs no new tagging infrastructure, just more call sites setting one more env var that children inherit for free.
- `dashboard/electron/main/loops.js` + its `index.js` `ipcMain.handle('loops:...')` registration + `HealthDashboard.jsx`'s sub-view-tab list (`checks`, `loops`, `agents`, `readiness`, `reviews`) — the established "Vitals > X" wiring pattern (ADR 0083). I add `processes` and `systems` sub-views the same way, not a new tab framework.
- `tests/test_machine_resources.py`'s fixture style (plausible captured command output, not live system calls) — reused for every new parser test.

**Why this is the simplest sufficient approach:** one collector feeds the process table, the system panes, the flight recorder *and* the menu bar meter, so "menu bar and Vitals show the same numbers from one source" (AC) is true by construction, not by syncing two readers after the fact.

**Where it spends/saves:** sampling Decision A (trigger-first, on-screen-only, store-on-change) means the background cost is ~0 when nobody is looking — this is what makes the "<1% CPU in the background" AC achievable without a throttle bolted on afterward. It does spend new disk (a 7‑day raw + 90‑day hourly + indefinite daily rollup table) and spends real new code (process enumeration/grouping didn't exist before).

**Phone-OS / capability fit:** per-machine history visible from any machine (north star 2) reuses the sync layer already in place; stamped copies make a remote machine's view honest rather than falsely live. It leaves Gil more capable: the ticket's own motivating case (18:17 freeze, 7.5GB of kernel log read by hand) becomes a one-glance scrub-back instead of manual log archaeology — a tool that raises what he can see, not something that does his diagnosis *for* him (Quit/Force Quit stay owner-initiated, never MARVIN's own call, per #846).

**Correction to the ticket's own "builds on" framing:** `gh issue view` shows #909, #925, #1198, #1201 are all still **OPEN** — none of them exist to build on yet. #1227's own "What it must do" list independently requires the per-machine system panes (#909's scope) and the menu bar meter (#925's scope) to satisfy its acceptance criteria ("the menu bar and Vitals show the same numbers from one source" can't be tested without a menu bar meter existing). So this plan builds minimal real versions of both inside #1227 rather than deferring to tickets with no code behind them, and the task list below notes closing #909 and #925 as superseded once this merges — stated as a note for the owner's review, not a silently-made decision, since the ticket text already mandates building these pieces.

**Decisions:** all three of this ticket's own Decisions (history retention, kill-buttons, sampling) are already answered by the owner in the issue comments. No new Decisions section is needed — nothing else in this plan is genuinely ambiguous enough to need owner buttons; the calls below (sub-tab placement, tagging scheme, deny-list) are ordinary implementation choices justified by existing precedent, not open questions.

## Tests to write first

From "How we'll try to break it":
1. 2,000 processes present — enumeration stays bounded/time-boxed, table truncates to top-N + "N more" rather than hanging.
2. A fork bomb — same bound; grouping sum doesn't choke, sampler still reports (doesn't itself become the next thing starving the machine).
3. A process that exits mid-sample — enumeration handles a pid disappearing between listing and detail-read (`ps`/`/proc` race) without crashing the sample.
4. A zombie process — shown as zombie (state `Z`), excluded from CPU/mem sums, never silently dropped.
5. A machine asleep/unreachable — reader shows last known value plus age via `stamped.read()`, never as live; exactly at `tolerance_s` is not stale (reuse `lib/tests/test_stamped.py` cases).
6. Processes owned by another user — permission-denied fields show `n/a` for the blocked fields, not a crash, not a 0.
7. A sandboxed app hiding its numbers — same `n/a`-on-EPERM path as #6, not special-cased.
8. The Linux box: no GPU/ANE counters — always `n/a`, never `0`.

AC-driven tests:
9. Parsed process table's top 20 by CPU and by memory matches a recorded `ps`/`/proc` fixture within 5%.
10. Scrubbing to a past minute reconstructs the processes/groups exactly as the recorded samples had them (replay test, like `test_machine_resources.py`'s fixture style).
11. The collector's background cost: a test asserting it does nothing (no process walk, no write) between triggers and while nothing is on screen — "costs under 1%" is enforced by not running, not measured live.
12. The collector keeps reporting correctly when `read_level()`-equivalent calls are slow/blocked (machine at 100% load) — time-boxed subprocess calls, never hangs.
13. Menu bar meter and Vitals dashboard, given the same flight-recorder row, render identical numbers (one shared view-model function, tested once, used twice).

Additional misuse the ticket's list didn't name:
14. Malformed/truncated/huge sampler output (extend `test_machine_resources.py`'s existing truncation/empty-string cases to the new per-process and thermal fields).
15. Each dependency failing: `ps`/`top`/`ioreg`/`pmset` missing, erroring, or timing out individually — collector degrades that one field to `n/a`/`not enough data yet`, never blocks the rest.
16. Concurrent writers: the dashboard's Vitals tab open *and* the menu bar meter open at once, both triggering collection — no duplicate flight-recorder rows, no DB lock corruption (reuse `history_store.py`'s existing write pattern).
17. A rollup run (raw→hourly, hourly→daily) running while a scrub query reads the same table — reader never blocked or shown a half-rolled-up gap.
18. Clock jump / machine sleeps mid-sample — age never negative, a future timestamp is flagged (reuse `stamped.py`'s existing `future` handling, don't reimplement).
19. A corrupted or absent `MARVIN_WORK_UNIT` tag, or an oversized one — grouping falls back to "ungrouped", never crashes on a bad tag.
20. A reservation lease file (`~/.agents/reservations/*.json`) that's corrupt or hand-edited — the Vitals reservations pane ignores it and shows "no active reservations," never blocks the rest of the tab (same fail-open rule #1201 itself specifies).
21. Person's mistakes / adversarial UI use:
    - Force Quit clicked twice rapidly on the same row — second click is a no-op (pid already gone), not a second kill attempt or a crash.
    - Quit/Force Quit attempted on a process on the system deny-list (`launchd`, `kernel_task`, `WindowServer`, etc.) — refused client- and server-side, logged as refused.
    - Quit attempted on a pid that was recycled since the table was drawn — server re-verifies pid *and* start-time before acting; mismatch refuses rather than killing the wrong process.
    - Any code path other than the one explicit button-click IPC handler attempting to call the kill action — rejected; there is no internal/automated caller of this path (enforces #846: MARVIN itself never kills anything).
22. Every new parser/grouping function gets a mutation-style check: a change to the output with no matching test change is treated as a verify failure, per the no-silent-drift rule.

## Task List

1. **Collector core** — add `lib/vitals_collector.py`: wraps and extends `machine_resources.py`'s sampling (per-core CPU, thermal via `pmset -g therm` as a non-root proxy, disk/network I/O deltas, ANE/energy-impact probed and, if no non-root reading exists, recorded as a documented blocked step showing `n/a` — never fabricated), gated by the trigger rule (Decision A): fires on memory-pressure/thermal-pressure change (reusing `memory_guard.PressureSource`), job start/end (`job_report.py` hook), and "something is on screen" (an IPC flag from the dashboard renderer and the menu bar app); stores a row only when a value changed.
2. **Retire the fixed-cadence job** — migrate `machine_resources.py`'s 30s launchd sampler onto the new trigger-based collector (fold its parsing logic in; drop the fixed interval) so there is exactly one sampling cadence, matching Decision A and the "one source" AC.
3. **Process enumeration & grouping** — `lib/vitals_processes.py`: `ps -axo`/`/proc` based process-tree walk (pid, ppid, uid, state, cpu, rss, threads), zombie/EPERM/exited-mid-sample handling, bounded for 2k+ processes; grouping by `MARVIN_WORK_UNIT` env tag with sums per group.
4. **Tagging call sites** — set `MARVIN_WORK_UNIT` in `lib/helper_tab.py`, the ticket pipeline's builder spawn, `task_dispatch`, the merge gate's test-run spawn, and `job_report.py run()` (ticket/chat/merge/job tags); children inherit via env, no further code needed.
5. **Flight recorder storage** — extend `~/.agents/var/marvin.db` (via `history_store.py`'s existing schema/connection pattern) with `vitals_samples` (7-day raw), `vitals_hourly` (90-day rollup), `vitals_daily` (indefinite rollup); a small rollup script wrapped the same way other jobs are (`job_report.py`).
6. **Headroom read, shared** — expose memory pressure/compression/swap/load-per-core as one reusable function in the collector so a future #1198 reads it instead of re-implementing it.
7. **Reservations display (read-only)** — read `~/.agents/reservations/*.json` if present (the shape #1201's own text defines); render "no active reservations" when absent or corrupt; build no lease-taking logic (that belongs to #1201).
8. **Linux box support** — `/proc/meminfo`, `/proc/loadavg`, `/proc/pressure`, `/proc/[pid]/stat|status|io`, GPU/ANE always `n/a`.
9. **Owner actions** — Inspect/Quit/Force Quit: confirm dialog client-side, server-side pid+start-time re-verification, a documented system-process deny-list, every action logged, reachable only from the one button-click IPC path.
10. **Dashboard wiring** — `dashboard/electron/main/vitals_processes.js` and `vitals_systems.js` (same shape as `loops.js`), registered in `index.js` as `ipcMain.handle('vitals:...')`; `HealthDashboard.jsx` gets two new sub-views (`processes`, `systems`) alongside `checks`/`loops`/`agents`; a scrub-back control reading the flight recorder.
11. **Menu bar meter** — a native `LSUIElement` macOS app (per the `brain-map/DesktopLive/main.swift` precedent #925 itself cites to avoid flashing), showing CPU/GPU bars + verdict dot, reading the same collector output as the dashboard.
12. **Tests** — write all 22 tests above first, in `lib/tests/` alongside `test_machine_resources.py`/`test_memory_guard.py`/`test_stamped.py`'s existing style, before the corresponding implementation step.
13. **Screenshots** — capture Vitals > Processes and Vitals > Systems at full width and under 900px for the PR, per AC.
14. **PR note** — flag #909 and #925 as superseded by this PR's system panes and menu bar meter, for the owner to close.