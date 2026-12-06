## North-star fit

**Reuses before adding anything new:**
- `lib/history_store.py` (ADR 0066, marvin#449) — the existing SQLite record of "what MARVIN did on both Macs," with JSONL outboxes, `ssh_reader`/`load_sources` for cross-machine pulls, and `ship_to`/`remote_macs()` for copies (which already excludes the Linux box as a copy *recipient* per ADR 0069, while still letting it be a source). Vitals' flight recorder registers as one more stream (`vitals-samples`) instead of inventing a second SQLite store or a new sync transport.
- `lib/stamped.py` + its JS twin `dashboard/electron/main/stamped.js` (marvin#1223) — every per-machine snapshot gets the `{host, generated_at, alive_at, tolerance_s}` envelope, so "asleep/unreachable → last known plus age, never shown as live" is the existing contract, not new logic.
- `dashboard/electron/main/peer_copy.js` / `webhook-server/copy_route.js` (marvin#1223) — the existing `/copy/<name>` allow-listed, Tailscale-only endpoint and `fetchCopyFrom()` helper, for the "latest snapshot" read path (adding one name to its allow-list), rather than a new HTTP surface.
- `lib/memory_guard.py`'s `read_level()`/`read_swap_used()` sysctl pattern and its `record()` JSONL-append-with-trim convention — reused for system-pane reads and for the action audit log, instead of a new logging helper.
- `dashboard/src/components/HealthDashboard.jsx`'s severity-card / staleness-opacity / `MoonIcon` conventions, and `ToolsView.jsx`'s filter/table structure — reused for Vitals' visual language instead of inventing a new design system.
- `lib/job_report.py` (the one choke point for every launchd job, marvin#1123/ADR 0083) — reused as the registration point for "timed job" grouping.

**Simplest sufficient approach:** the only genuinely new pieces are (1) a cross-platform sampler (process + system reads), because nothing in the repo reads processes today, (2) a small PID→unit-of-work registry, because no such mapping exists anywhere, and (3) a retention/rollup job, because no code in the repo ever ages SQLite rows down to coarser summaries. Everything else — storage, cross-machine distribution, freshness, audit logging, UI chrome — is wiring onto existing modules.

**Where it spends/saves:** per north star 1, sampling is trigger-based and screen-gated (Gil's `sampling` decision), so the ongoing cost is near zero when nobody is looking, at the cost of this ticket also having to build that gating rather than a lazy poll loop. Reusing `history_store.py` saves a second sync pipeline and a second SSH-reader implementation.

**Phone-OS direction:** a recorded, cross-machine, queryable view of every machine (north star 2's "reachable from anywhere, works offline via last-known") is a direct step toward MARVIN-as-OS; it also removes a real outside dependency (TMOG, Activity Monitor).

**Capability, not passivity:** this replaces manual kernel-log spelunking (the ticket's own case study: 7.5 GB of logs read by hand) with one glance, and keeps every destructive action owner-initiated with a confirm — it makes Gil faster and better-informed, it doesn't act for him.

**A note against scope creep:** the ticket's "Builds on" list names #909 (per-Mac CPU/GPU/mem/thermal), #925 (native menu-bar app), #1201 (reservations) and #846 (pause-not-kill design) as *existing* work "this ticket is the process-level layer on top of." I checked all four: **none are built.** `lib/memory_guard.py` only reads kernel pressure level + swap total, no per-core load, no GPU, no thermal, no per-process anything. `dashboard/electron/main` has no `Tray` at all. `~/.claude/reservations/` doesn't exist. #846 is still an open design doc. Since #1227's own "System panes" bullet duplicates #909's exact scope, and there's nothing to avoid duplicating, this plan builds the shared per-machine sampler itself (closing #909's gap as a side effect, not a parallel build) but explicitly **excludes** the standalone native menu-bar `.app` (that's #925's distinct, separately-ticketed scope: `LSUIElement`, launchd login item, alive with the dashboard closed) and the full reservation-lease *producer* (#1201's job-side lease logic) and the automatic pause-vs-kill guard logic (#846). Vitals will *read* `~/.claude/reservations/*.json` if present (shows "no reservations" otherwise) and exposes one shared read function both Vitals and a future #925 tray can call — satisfying #1227's own "same numbers, one source" AC without building #925's tray chrome here. This is a scope call I'm making, not a preference choice for Gil, because it's about build sequencing, not a design tradeoff.

## Decisions

<!-- marvin:decisions -->
### cross-machine-live: How fresh should another machine's numbers be in Vitals while you're looking at them?
- [ ] On-demand pull over SSH when that machine's pane is open, refreshed every few seconds while watching (truly live, highest SSH/CPU cost) (recommended)
- [ ] Batched: rely on `history_store.py`'s existing 5-minute sync; a peer's numbers can lag up to 5 minutes
- [ ] Peer push: each machine pushes its own snapshot to the others on every sample (a new always-on channel, highest ongoing cost)

### remote-actions: May Quit / Force Quit act on a process on a *different* machine than the one Vitals is running on?
- [ ] Yes, over the same SSH/Tailscale channel already used for cross-machine reads, with the same confirm + never-system-processes + logged rules (recommended)
- [ ] No — Inspect/Quit/Force Quit only work on the machine Vitals is running on; viewing another machine's table stays read-only

## Tests to write first

From the ticket's "How we'll try to break it":
1. A fixture with 2,000 processes samples without exceeding the latency/CPU budget.
2. A simulated fork bomb (rapidly-changing process set) doesn't make the sampler fall behind or crash — each `psutil` call is per-process try/excepted.
3. A process that exits between enumeration and per-process read (`NoSuchProcess`) is skipped, not fatal to the sample.
4. A zombie process is shown with zero CPU/mem, not dropped and not crashing the group-sum.
5. A machine asleep/unreachable: Vitals shows the last `stamped.py` copy with age, via `peer_copy`'s `producerUnreachable` path — never silently "live."
6. Processes owned by another user: shown with whatever `psutil` can read for them (name, pid, owner), never crashing on `AccessDenied` for the fields it can't.
7. A sandboxed app that hides its real resource numbers: shown with whatever is readable, not zeroed or guessed.
8. The Linux box: GPU/ANE columns render `"n/a"`, never `0`, for every box process and for its system pane.

Acceptance criteria, made concrete as tests:
9. Fixture-based: for a recorded Activity-Monitor-and-`ps`/`/proc` pair taken at the same instant, Vitals' top-20-by-CPU and top-20-by-memory match within 5%.
10. Scrubbing to a past minute replays the exact stored sample (processes + groups) for that minute, not an interpolation.
11. Sampler CPU cost stays under 1% in the background (gated/idle) state, measured over a run; a second test pins CPU to ~100% (busy-loop fixture) and confirms the sampler still returns a reading rather than hanging or dying.
12. The same underlying read function backs both the Vitals IPC call and the (future) menu-bar data path — a test asserts they are the same function/module, not two independently-written readers that could drift.
13. A snapshot screenshot test (or Storybook-style check) confirms the process table renders without horizontal overflow at full width and at <900 px (per the "Gil views mockups narrow on the Mini" convention).

Misuse the ticket's list didn't name:
14. Bad/malformed input: a hand-corrupted or power-loss-truncated `vitals-samples.jsonl` line is skipped (reuse `history_store.load()`'s existing "malformed" counter), never crashes the loader.
15. Empty input: right after boot, before the first sample — Vitals shows "no data yet," never an empty table that reads as "zero processes running."
16. Dependency failure: `psutil` itself unavailable/broken on one machine (e.g. a Linux box missing a kernel feature) — that machine's pane shows "can't read this machine," the other two machines still work.
17. Repeats/concurrency: two Vitals windows open on the same machine at once don't spawn two independent samplers (test a single-sampler-per-machine guard, e.g. a lock file), so the <1% CPU budget holds regardless of window count.
18. Wrong permissions: Quit/Force Quit on a process not owned by the current user, or on a root/system process, fails with a clear message and is logged as refused — never attempts privilege escalation.
19. Stale state: clicking Quit on a row whose process already exited (race between the last sample and the click) handles `ESRCH`/`NoSuchProcess` gracefully, no crash, UI says "already gone."
20. A person's mistake: Force Quit without going through the confirm step is impossible to trigger from the UI (test the confirm gate itself, not just the backend check).
21. A corrupt/hand-edited `~/.claude/reservations/*.json` is ignored and reported, never blocks the reservations panel (same fail-open contract #1201 already specifies for its own readers).
22. Outward-facing surface: the new `/copy/vitals-latest` allow-list entry rejects non-Tailscale/non-loopback origins and oversized payloads, exactly like the other four `copy_route.js` entries (one shared test fixture, not a new security model).
23. If `remote-actions` is answered "yes": a remote Quit/Force Quit command is never built by string-interpolating a PID or hostname into a shell command (test against command-injection-shaped PIDs/hostnames, even though real PIDs are numeric — defence in depth).
24. Cross-platform `ru_maxrss`/process-field units: a Linux sample and a macOS sample of the same conceptual field (e.g. memory) are normalized to the same unit before display — a test catches a KB-vs-bytes mismatch.

## Task List

1. **Spike (verify, don't assume):** on a real Mac, check what `powermetrics`/`ioreg`/`IOReport`-based aggregate GPU/ANE/energy-impact reading is possible *without root*. Record the result either way; if nothing is readable without root, mark those columns "n/a" and log it as the blocked step #909 already allows ("find a way that doesn't, or record it as a blocked step").
2. Add `psutil` as a new dependency (`requirements*.txt`); confirm it covers cross-platform process enumeration, per-process CPU/mem/threads/user/owner/parent, and (same-user, no root) `io_counters` on both macOS and Linux.
3. Build `lib/vitals_sampler.py`: one function that returns a single JSON-able snapshot (`{system: {...}, processes: [...]}`) for this machine — system pane (CPU per core, memory incl. compressed/swap, thermal, disk, network, GPU/ANE where readable) plus the full process list, each field normalized across macOS/Linux units.
4. Add the trigger/screen-gating logic (Gil's `sampling` decision): hook memory-pressure and thermal-change notifications (reuse `memory_guard.py`'s `PressureSource` pattern), job/ticket start-and-end events, and a "something is on screen" flag (Vitals open or — once #925 exists — the tray showing); sample only then, and append a line to `~/.claude/logs/vitals-samples.jsonl` only when a value actually changed.
5. Register `vitals-samples` as a stream in `lib/history_store.py` (or a thin wrapper calling its existing `load_sources`/`ssh_reader`/`ship_to`), so storage, cross-machine pull, and copy-shipping (with the Linux box already excluded as a copy recipient per ADR 0069) come for free.
6. Build `lib/vitals_rollup.py`: the new 3-tier retention job — prune 10-second-equivalent detail past 7 days into hourly summaries, prune hourly past 90 days into daily summaries kept indefinitely (Gil's `history` decision). Wire it to run on a schedule (reuse `job_report.py`'s launchd-job wrapping).
7. Build `lib/pid_registry.py` (or extend `job_report.py`): a small live map of `{pid, label, kind, started_at}` per machine, pruned of dead PIDs on each sampler run. Wire registration calls into `job_report.py` (timed jobs — one choke point) and locate + wire the 3–4 other spawn points (helper-tab, ticket-pipeline claim, merge-gate test run, model-queue job) during implementation.
8. In `vitals_sampler.py`, use the PID registry plus each process's parent/child tree to produce MARVIN-aware group rows (children summed under one row), falling back to ungrouped rows for anything unregistered.
9. Add `vitals-latest` to `webhook-server/copy_route.js`'s `COPY_NAMES`/`COPY_PATHS` allow-list (small, stamped snapshot file) and call `fetchCopyFrom()` per known peer (not the single-producer `createPeerCopies` wrapper, since every machine is its own producer here) for the "live" cross-machine read path — implementation depends on the `cross-machine-live` decision above.
10. Add Electron IPC handlers (`vitals:status`, `vitals:history`, `vitals:act`) in `dashboard/electron/main/index.js`, following the existing `health:*` handler pattern; `vitals:history` queries `history_store`'s SQLite `events` table by `(stream, device, ts range)`.
11. Build the owner-initiated actions: Inspect (open files/ports for a pid — likely `lsof`), Quit (`SIGTERM`), Force Quit (`SIGKILL`), each gated by a confirm dialog, a system-process/root-UID denylist check, and a JSONL audit log entry (reuse `memory_guard.py`'s `record()` convention). Scope per the `remote-actions` decision above.
12. Add the reservations panel: read `~/.claude/reservations/*.json` if the directory exists (it won't yet, since #1201 is unbuilt), render "no reservations held" otherwise — forward-compatible, no dependency on #1201 landing first.
13. Build the Vitals React tab: add `{ id: 'vitals', label: 'Vitals' }` to `dashboard/src/lib/tabs.js`; new `VitalsTab.jsx` with per-machine system panes (reusing `HealthDashboard.jsx`'s card/severity/staleness conventions) and the process table (sortable headers, search box, filter chips — new, since no existing generic sortable table component was found; follow `ToolsView.jsx`'s Tailwind table conventions).
14. Build the history-scrub control (a time slider/scrubber over the queried range) that re-issues `vitals:history` for the selected instant and re-renders the table as it was then.
15. Screenshot/visual check at full width and at <900 px width, per the PR-screenshot acceptance criterion.
16. Write the tests listed above (one PR, tests alongside each module as it's built, not deferred to the end).
17. Update `CONTEXT.md`'s Vitals section with any newly-settled terms this build introduces (e.g. "flight recorder," "MARVIN-aware grouping," "PID registry") if they don't already have a clean definition there.
18. In the PR description, note that this work satisfies #909's acceptance criteria as a side effect and recommend closing #909 as satisfied-by-duplicate rather than building it separately later.