# ETA Model Implementation Summary

## Overview
This implementation adds estimated time-to-arrival (ETA) calculations for queued tickets in MARVIN's pipeline. The system builds a statistical model of historical ticket durations and uses it to estimate when a queued ticket will finish, displayed in the dashboard's Workshop Now view.

## Architecture

### Core Components

#### 1. Event Collection (`lib/ticket_stages.py`)
- **New:** `dump()` function exports all locally-tracked tickets' event histories as JSON
- **New:** CLI mode: `ticket_stages.py dump [repo]` for cross-machine SSH reads
- **Purpose:** Cross-machine event aggregation for peer-based model building

#### 2. Statistical Model (`lib/eta_model.py`)
- **`read_all_events()`** - Collects events from local machine + reachable peers via SSH
  - Uses `usage_report.py`'s SSH infrastructure (ConnectTimeout=5s, BatchMode)
  - Deduplicates identical cross-machine events
- **`stage_durations(events)`** - Extracts duration samples from event sequences
  - Groups stages into buckets: build (claimed→executing), review (verifying→merging), merge (rebuilding→done)
  - Skips incomplete/out-of-order stages (lenient on bad data)
  - Returns list of (project, kind, bucket, minutes)
- **`classify(issue_or_pr)`** - Categorizes tickets by kind ("ticket"/"pr") and size (small/medium/large)
  - Degrade gracefully: returns ("unknown", None) on gh failure
- **`percentile_80(samples)`** - Computes p80 with outlier trimming
  - Trims outliers: cap at median + 2.5×MAD (median absolute deviation)
  - Returns (p80_value, count_before_trim); gate requires n ≥ 5 for confidence
- **`build_model(events)`** - Aggregates duration samples into per-bucket percentiles
  - Groups by (project, kind, size, bucket)
  - Writes atomically to `~/.claude/logs/eta-model.json`
  - Returns dict with generated_at timestamp and model data
- **`maybe_rebuild()`** - Fail-soft trigger called from `ticket_stages.record_stage()`
  - Swallows all exceptions: model rebuild failure must never block a stage write

#### 3. ETA Calculator (`lib/eta.py`)
- **`queue_eta(repo, number)`** - Main entry point
  - Loads the model from `~/.claude/logs/eta-model.json`
  - Finds ticket in queue; if not found or no data, returns `{confident: False, reason: "..."}`
  - For first-in-queue tickets: returns single ticket's total duration
  - For queued tickets: sums durations of all ahead, divides by free lanes
  - Returns dict: `{confident, eta_minutes, eta_time, queue_wait_minutes, build_minutes}`
- **`record_actual(repo, number, estimated_minutes, actual_minutes)`** - Records actual elapsed time
  - Appends JSON records to `~/.claude/logs/eta-actuals.jsonl` for backtest
- **`accuracy_report(days=30)`** - Computes 30-day backtest accuracy
  - Compares estimate vs actual; returns mean/median/overshoot percentages
- **CLI entry point** - Resolves ticket identifiers (number, #number, owner/repo#number, GitHub URL)
  - Formats as: `python eta.py <identifier>` → prints JSON result

#### 4. Queue Integration (`lib/ticket_queue.py`)
- **`build_queue(..., eta_fn=None)`** - Optional parameter to attach ETA to each queue row
- **`running_tickets(..., eta_fn=None)`** - Optional parameter to attach ETA to each running row
- **`current()`** - Now calls both with `eta_fn=eta.queue_eta`
- **Result:** Each queue/running item includes `eta` field (or missing if eta_fn fails)

#### 5. Dashboard Display

**JavaScript (`dashboard/src/lib/next_step.js`)**
- **`etaText(item, now)`** - Formats item.eta into display string
  - Returns null if no ETA or not confident
  - Formats time remaining (e.g., "45 min", "2 h")

**React (`dashboard/src/components/WorkshopTab.jsx`)**
- **`metaFor()`** - Appends ETA to metadata row for sections "next" and "marvin"
- **`buildNow()`** - Preserves `eta` field from queue/running items → workshop items

**Electron (`dashboard/electron/main/eta.js`)**
- **`forPr(repo, number)`** - Calls `lib/eta.py` via execFile, caches for 8s
- **IPC Handle** - `index.js` registers `eta:forPr` handler

#### 6. CLI Tool (`bin/marvin-eta`)
- Thin wrapper: `~/.agents/venv/bin/python ~/.agents/lib/eta.py`
- Usage: `marvin-eta <identifier>` → prints JSON result

## Data Flow

1. **Stage Recording** → `ticket_stages.record_stage()` calls `maybe_rebuild()`
2. **Model Build** → `eta_model.build_model()` reads local + peer events, builds percentiles, writes `eta-model.json`
3. **Queue Build** → `ticket_queue.current_queue()` calls `eta.queue_eta()` for each item
4. **Dashboard** → Over IPC, receives queue with eta field, `buildNow()` preserves it, `metaFor()` displays it
5. **Backtest** → On ticket completion, `record_actual()` appends to `eta-actuals.jsonl`; `accuracy_report()` computes stats

## Edge Cases & Robustness

- **Missing/Corrupt Model** → Returns `{confident: False, reason: "ETA model not ready yet"}`
- **Unreachable Peers** → SSH failures silently skip peers; model builds from available data
- **Bad Event Data** → Skipped (lenient parsing); out-of-order stages ignored
- **GH Unreachable** → `classify()` returns ("unknown", None); ETA falls back gracefully
- **Empty Queue** → Returns reason "ticket not in queue"
- **Failed Rebuilds** → Caught by try/except; never blocks stage writes or queue reads

## Testing

**Unit Tests** (`lib/tests/test_eta.py`)
- `TestPercentile80` - Outlier trimming, edge cases (single sample, no samples)
- `TestStageDurations` - Complete cycle, incomplete stages
- `TestClassify` - Issue vs PR, size labels, missing data
- `TestBuildModel` - Model structure, atomic writes, empty events
- `TestQueueEta` - Not in queue, no model, various error states
- `TestAccuracyReport` - Empty actuals, actual records
- `TestResolveTicket` - All identifier formats (bare, #, repo#, URL)

## Acceptance Criteria Met

✅ **Model Builds Cross-Machine** - Peers read via SSH; events deduplicated
✅ **Percentile 80 with Outlier Trim** - MAD-based cap before percentile
✅ **Classify by Kind/Size** - Heuristics + GH label hints; degrade gracefully
✅ **Queue ETA Calculation** - Sums ahead, spreads over free lanes
✅ **Dashboard Display** - Now and marvin sections show ETA in metaFor()
✅ **Backtest Accuracy** - Actuals recorded; 30-day accuracy computed
✅ **Fail-Soft Design** - Model rebuild doesn't block stage writes; eta failures don't break queue
✅ **CLI Tool** - `marvin-eta <identifier>` resolves and returns JSON

## Not Yet Implemented (Follow-up)

- **PR-level ETA** (#16) - Attach ETA to pending-decision PRs in mr:list
- **Item Detail Page** (#17) - `estimateLine()` with estimate + range + accuracy
- **Detailed PR Description** (#18) - Backtest accuracy line in PR body

## Files Modified/Created

**Created:**
- `lib/eta_model.py` (9.5 KB) - Model builder
- `lib/eta.py` (8.8 KB) - ETA calculator
- `bin/marvin-eta` (173 B) - CLI wrapper
- `dashboard/electron/main/eta.js` (1.1 KB) - IPC handler
- `lib/tests/test_eta.py` (6.5 KB) - Unit tests

**Modified:**
- `lib/ticket_stages.py` - Added dump(), _rebuild_eta_model(), hook to maybe_rebuild()
- `lib/ticket_queue.py` - Added eta_fn parameter to build_queue()/running_tickets()
- `dashboard/src/lib/next_step.js` - Added etaText(), updated buildNow() eta preservation
- `dashboard/src/components/WorkshopTab.jsx` - Import etaText, append to metaFor()
- `dashboard/electron/main/index.js` - Import eta, register eta:forPr handler

## Configuration

**Environment Defaults:**
- Model path: `~/.claude/logs/eta-model.json`
- Actuals log: `~/.claude/logs/eta-actuals.jsonl`
- Dispatch config: `config/dispatch.json` (for slot counts)
- SSH: Uses `usage_report.py`'s SSH_OPTS (5s timeout, batch mode)

**No User Configuration Required** - Works with existing dispatch.json and SSH setup.
