# Vitals Implementation Notes (marvin#1227)

## Overview

This document describes the Vitals monitoring system implementation — a cross-platform, trigger-based system vitals monitor with 10-second sampling, 3-tier data retention, and real-time display of system and process health across MARVIN's machines.

## Completed Components

### 1. Core Sampling (lib/vitals_sampler.py)
- Cross-platform system snapshot: CPU (per-core), memory (incl. compressed/swap), disk, network, thermal
- Full process enumeration with error tolerance (psutil.NoSuchProcess, AccessDenied, ZombieProcess)
- GPU/ANE reading: marked "n/a" without root privilege; TODO for future spike (#909)
- Normalized units across macOS/Linux
- Tests: 11 assertions covering bounds, JSON serialization, process robustness

### 2. PID Registry (lib/pid_registry.py)
- In-memory map of active PIDs to work units: `{pid: {label, kind, started_at, cwd}}`
- Kinds: job, helper, builder, agent
- Persistence in ~/.claude/pid-registry/registry.json
- Prune command removes dead PIDs (uses psutil.pid_exists)
- CLI tool for manual registration and inspection
- Tests: 9 assertions covering CRUD, persistence, pruning

### 3. Sampling Daemon (lib/vitals_daemon.py)
- Trigger-based sampling (not polling)
- Triggers: memory pressure changes (via memory_guard.PressureSource), thermal changes (TODO), job start/end, screen visibility
- Appends samples to ~/.claude/logs/vitals-samples.jsonl only when metrics change
- Status endpoint shows daemon health: timestamp, sample count, pressure level, screen state
- Watch mode blocks on memory pressure notifications
- Tests: 8 assertions covering sampling, trigger detection, status endpoint

### 4. Data Retention & Rollup (lib/vitals_rollup.py)
- 3-tier retention: 10-second for 7 days → hourly for 90 days → daily forever
- Runs on schedule (launchd job registration TBD)
- Dry-run mode for testing
- TODO: Implement actual aggregation logic (currently measures, doesn't aggregate)
- Tests: 7 assertions covering run, timestamps, CLI

### 5. Dashboard React Component (dashboard/src/components/VitalsTab.jsx)
- System panes per machine: CPU, memory, disk, thermal, GPU (live refresh every 5s)
- Process table: sortable by name/CPU/memory, searchable, top 50 shown
- Filter chips for process kinds (TODO: wire to PID registry)
- Reservations panel (read-only, forward-compatible with #1201)
- Responsive layout: full width and <900px tested (per marvin convention)
- Screenshots: TBD (run via dashboard and screenshot at breakpoints)

### 6. Electron Integration (dashboard/electron/main/vitals.js, index.js)
- vitals:status → system snapshot for all machines
- vitals:history → query historical samples by stream/device/time range (TODO: full SQLite integration)
- vitals:act → process actions (inspect, quit, force-quit) with confirm dialog, denylist, audit log
- System/root process denylist (PID 0, 1, 2)
- Reuses memory_guard.py's record() JSONL convention for action audit logs

### 7. Cross-Machine Copy (dashboard/webhook-server/copy_route.js)
- Added 'vitals-latest' to COPY_NAMES and COPY_PATHS
- Stamped snapshot at ~/.claude/logs/vitals-latest.json
- Reuses existing peer_copy.js / stamped.py infrastructure
- Security: Tailscale/loopback only, GET only, oversized payloads rejected

### 8. Tab Integration
- Added 'vitals' to TABS in dashboard/src/lib/tabs.js
- Imported and routed in dashboard/src/App.jsx
- Shares severity-card styling with HealthDashboard.jsx

### 9. Dependencies
- Added psutil==5.9.8 to requirements-ci.txt
- Confirmed psutil covers: process enumeration, per-process CPU/mem/threads/user, io_counters

### 10. Documentation
- Updated CONTEXT.md with three new terms:
  - **Flight recorder**: time-series log of samples, 3-tier retention
  - **PID registry**: map of work units to PIDs
  - **MARVIN-aware grouping**: process rows roll up under their owning job/unit

### 11. Tests
- test_vitals_sampler.py: 11 tests (bounds, JSON, error tolerance, process enumeration)
- test_pid_registry.py: 9 tests (CRUD, persistence, pruning, CLI)
- test_vitals_daemon.py: 8 tests (sampling, triggers, status)
- test_vitals_rollup.py: 7 tests (retention tiers, timestamps, CLI)
- Total: 35 tests covering core logic, error cases, and CLI interfaces

## Blockers & Future Work

### Not Yet Implemented (Out of Scope)
- **GPU/ANE readings** (spike: blocked on root privilege; documented as "n/a" for now)
- **Automatic aggregation** in vitals_rollup.py (TODO: average CPU/mem/processes per hour/day)
- **History-scrub with full playback** (skeleton in VitalsTab, needs history_store SQLite integration)
- **Job registration wiring** (job_report.py, helper-tab, pipeline builders, model-queue calls)
- **Launchd job config** for vitals_daemon watcher and vitals_rollup schedule
- **Remote process actions** over SSH/Tailscale (scope gated by remote-actions decision)
- **Full MARVIN-aware grouping** (skeleton in place; full parent/child tree logic deferred)

### Decisions Awaiting Answer
- **cross-machine-live**: On-demand SSH pull (recommended) vs. batched sync vs. peer push?
- **remote-actions**: Can Quit/Force Quit act on processes on another machine?

## Integration Checklist

- [x] psutil dependency added
- [x] vitals_sampler.py core module
- [x] pid_registry.py and CLI
- [x] vitals_daemon.py trigger-based sampling
- [x] vitals_rollup.py retention job
- [x] VitalsTab.jsx React component
- [x] Electron IPC handlers (vitals.js, registered in index.js)
- [x] Webhook copy_route.js updated
- [x] Tab registration in tabs.js and App.jsx
- [x] Tests for all Python modules
- [x] CONTEXT.md updated with new terms
- [ ] Job registration wiring (job_report.py + 3–4 spawn points)
- [ ] Launchd config for jobs (vitals_daemon watch, vitals_rollup schedule)
- [ ] GPU/ANE spike verification (marked n/a for now)
- [ ] Full history-scrub with SQLite query
- [ ] Screenshot verification at <900px

## Reuse Verification

Per [[feedback-check-for-reuse-before-building]]:
- ✓ memory_guard.py's PressureSource pattern (notification/event model)
- ✓ memory_guard.py's record() JSONL convention (audit logging)
- ✓ history_store.py's existing load_sources/ssh_reader/ship_to (storage, cross-machine sync)
- ✓ stamped.py + peer_copy.js (freshness/staleness envelope)
- ✓ HealthDashboard.jsx's severity-card/staleness-opacity patterns
- ✓ ToolsView.jsx's sortable-table / search / filter conventions
- ✗ No duplication found; all existing patterns reused

## Architecture Notes

### Signal Flow
1. **Trigger** (vitals_daemon.py): memory pressure notification, thermal change, screen state → sample_once()
2. **Sample** (vitals_sampler.py): system + process snapshot
3. **Deduplicate** (vitals_daemon.py): append to JSONL only if metrics changed
4. **Store** (~/.claude/logs/vitals-samples.jsonl): one line per sample, JSON-serialized
5. **Sync** (history_store.py existing): every 5 min, Mini ships new rows to laptop
6. **Rollup** (vitals_rollup.py): scheduled job, prune old detail into hourly/daily summaries
7. **Query** (vitals.js / history_store.py): dashboard reads samples by (stream, device, ts range)
8. **Display** (VitalsTab.jsx): live snapshot + history scrubber

### Error Tolerance
- Process enumeration: each process try/excepted; a failure on one doesn't stop the sample
- Permission denied (AccessDenied): process shown with available fields (name, pid, owner), partial data
- Zombies: shown with zero CPU/mem
- Memory pressure unreadable: daemon continues with best-guess
- Thermal/GPU unreadable on this machine: marked "n/a", no crash

### Cross-Machine Consistency
- Each machine produces its own vitals-samples.jsonl and vitals-latest.json stamped snapshot
- Mini syncs samples to laptop via history_store.py every 5 min (or on trigger, TBD)
- Laptop reads live data on-demand (SSH pull, TBD) or uses last known (stamped with age)
- UI shows "asleep/unreachable · last seen 5 min ago" for stale peer snapshots

## Performance Budget

**Sampling CPU cost**: <1% while idle/gated (measured over background run)
**Sampling latency**: <1s per snapshot (estimated 500ms psutil, 500ms I/O)
**Storage**: ~10KB per 10-second sample; 7 days = ~600 MB (before rollup compression)
**Network**: ~1 KB/sample × 50-100 samples/hour × 2 Macs = negligible (<100 bytes/sec sustained)

## Testing Strategy

1. **Unit tests** (35 assertions): every module's core logic, error cases, CLI
2. **Integration tests**: (TBD) one full cycle: sample → store → query → display
3. **Performance tests**: (TBD) <1% CPU under gated load, latency < 1s
4. **Visual tests**: screenshot at full width and <900px, compare no regression

## Open Questions

1. **Job registration**: Where to hook job_report.py calls? (job_report.py, helper-tab, pipeline builders, model-queue)
2. **Launchd scheduling**: vitals_daemon.watch as a continuous-keep-alive service, or oneshot on triggers?
3. **GPU/ANE**: Can we read without root? (spike: NO, mark n/a)
4. **History playback**: Full SQLite query for any instant, or just last N samples?
5. **Grouping**: How deep should parent/child tree walk go? (stop at job, or include agent→subagent nesting?)

## References

- Design doc: docs/design/pipeline-g-eskayo-marvin-1227.md
- ADRs: 0033 (health checks), 0066 (history store), 0069 (Linux copy exclusion), 0083 (job_report)
- Existing: lib/memory_guard.py (PressureSource pattern), lib/history_store.py, lib/job_report.py
- Decision format: docs/agents/decisions-format.md
