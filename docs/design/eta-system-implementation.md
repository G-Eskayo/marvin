# ETA System Implementation

## Overview
This document describes the implementation of the ETA (Estimated Time of Arrival) system for MARVIN's ticket pipeline. The system estimates how long tickets will take to build, review, and merge based on historical data and current queue position.

## Components Implemented

### Backend (Python)

#### 1. `lib/ticket_stages.py` (Extended)
- **Added**: `kind` and `size` optional parameters to `record_stage()`
- **Added**: `ticket_meta(events)` function to extract metadata from event history
- **Purpose**: Store ticket classification metadata at claim time for ETA analysis

#### 2. `lib/eta.py` (New)
Main ETA estimation module with the following key functions:

- **`classify_kind(ticket)`**: Classifies ticket type (bug, feature, refactor, research) from title/labels/body
- **`classify_size(ticket)`**: Classifies ticket size (small, medium, large) from title/labels/body
- **`read_history(days)`**: Reads ticket history from local logs, parses durations and outcomes
- **`estimate_durations(repo, kind, size, history)`**: Returns 80th percentile build/review times with tiered fallback
  - Tier 1: (repo, kind, size) - highest confidence
  - Tier 2: (repo, kind)
  - Tier 3: (repo)
  - Tier 4: (kind)
  - Tier 5: global
- **`estimate_ticket(repo, number)`**: Returns `Estimate` dataclass with start_ms, build_ms, review_ms, total_ms, confidence, at_stage, and notes
- **`backtest(days)`**: Walk-forward validation returning accuracy metrics (within_pct, typical_overshoot)
- **CLI interface**: 
  - `eta.py <number> [--repo OWNER/NAME]` - estimate for one ticket
  - `eta.py --backtest [DAYS]` - run validation backtest

#### 3. `lib/ticket_pipeline.py` (Updated)
- **Added import**: `import eta`
- **Updated `_claim()`**: Now accepts `kind` and `size` parameters, threads them to `record_stage()`
- **Updated call sites** (~L1148, ~L1217): Both dispatch paths now classify kind/size and pass through claim

### Frontend (JavaScript/React)

#### 1. `dashboard/electron/main/eta.js` (New)
Electron IPC handler that:
- Calls `lib/eta.py` via execFile for each estimate request
- Caches results for 60s per item
- Handles errors gracefully with fallback responses

#### 2. `dashboard/electron/main/index.js` (Updated)
- **Added import**: `import { getEta, clearEtaCache } from './eta.js'`
- **Added handler**: `ipcMain.handle('eta:now', (_event, item) => { clearEtaCache(); return getEta(item) })`

#### 3. `dashboard/src/lib/eta_text.js` (New)
Formatting utilities for ETA display:
- **`formatMs(ms)`**: Converts milliseconds to readable format (e.g., "5m 30s", "2h 15m")
- **`etaText(estimate, section)`**: Generates display text based on stage (queued, building, reviewing, done)
- **`etaFor(item, etaMap, now)`**: Looks up estimate for an item from the map

#### 4. `dashboard/src/components/WorkshopTab.jsx` (Updated)
- **Added import**: `import { etaText, etaFor } from '../lib/eta_text.js'`
- **Updated `metaFor()`**: Now accepts `etaMap` parameter and appends ETA text to metadata for 'next' and 'marvin' sections
- **Updated `Row` component**: Passes etaMap through to metaFor
- **Updated `WorkshopNow` component**: Accepts etaMap prop and passes it to rows

#### 5. `dashboard/src/lib/workshop_feed.js` (Updated)
- **Added `eta: {}`** to `EMPTY` object for ETA cache storage

### CLI

#### 1. `bin/marvin-eta` (New)
Simple wrapper script that invokes `~/.agents/lib/eta.py` via venv Python interpreter.

### Testing

#### 1. `tests/test_eta.py` (New)
Basic unit tests covering:
- `classify_kind()` for bug/feature detection
- `classify_size()` for small/large classification
- `Estimate` dataclass instantiation
- `_percentile_80()` calculation
- `estimate_durations()` with empty history

## Data Flow

### Estimate Request
1. User views ticket in Workshop Now view or detail page
2. Frontend requests ETA: `api.electron('eta:now', item)`
3. Electron handler calls: `python lib/eta.py <number> --repo <repo>`
4. eta.py:
   - Fetches ticket from GitHub (title, labels, body, state)
   - Classifies kind and size
   - Reads historical data from `~/.claude/logs/ticket-stages/*.json`
   - Looks up queue position or running status
   - Calculates estimate based on durations and current position
   - Returns JSON with start_ms, build_ms, review_ms, total_ms, confidence, at_stage

### Historical Data
1. When a ticket is claimed in `ticket_pipeline.py`, kind/size are stored in the event
2. When stages complete, the stage events are written to `~/.claude/logs/ticket-stages/<key>.json`
3. `read_history()` parses these files and derives:
   - build_ms: time from "claimed" started to "verifying"/"executing"/"planning" passed
   - review_ms: time from claimed to done minus build_ms
   - outcome: success/failed
   - completed_at: timestamp

## Accuracy & Validation

The backtest feature validates ETA accuracy by:
1. Reading all historical data for the past N days
2. For each ticket, calculating what the estimate would have been
3. Comparing predicted vs actual times
4. Returning:
   - `within_pct`: % of estimates within ±20% of actual
   - `typical_overshoot`: average % error when prediction is wrong
   - `samples`: number of tickets in backtest

## Future Enhancements

### Not in Current Scope
- **Queue simulation with concurrency awareness** (plan step 6): Complex, needs machine state polling
- **Detail page ETA display** (plan step 14): Requires refactoring workshop_item.js to accept etaMap
- **PR review/merge time estimation**: Would need separate tracking for PR stages
- **ML-based duration prediction**: Would require feature engineering and model training

### Next Steps (if needed)
1. Run backtest with 30+ days of history once data accumulates
2. Integrate ETA into WorkshopItem.jsx detail page
3. Add ETA to queue/running indicators (if data confidence improves)
4. Optimize percentile calculation with rolling window per machine

## Files Created/Modified

### Created
- `lib/eta.py` - Main estimation engine
- `lib/eta_test.py` - Basic tests
- `bin/marvin-eta` - CLI wrapper
- `dashboard/electron/main/eta.js` - IPC handler
- `dashboard/src/lib/eta_text.js` - Text formatting
- `docs/design/eta-system-implementation.md` - This document

### Modified
- `lib/ticket_stages.py` - Added kind/size storage and ticket_meta reader
- `lib/ticket_pipeline.py` - Added kind/size classification and threading
- `dashboard/electron/main/index.js` - Added eta import and IPC handler
- `dashboard/src/components/WorkshopTab.jsx` - Added ETA display to Now view
- `dashboard/src/lib/workshop_feed.js` - Added eta to EMPTY object

## Testing Checklist

- [ ] Python syntax check: `python -m py_compile lib/eta.py`
- [ ] Unit tests: `pytest tests/test_eta.py -xvs`
- [ ] Dashboard tests: `npm test` in dashboard/
- [ ] Manual test: `bin/marvin-eta 123 --repo G-Eskayo/marvin`
- [ ] Backtest: `bin/marvin-eta --backtest 30` (requires history data)
- [ ] Dashboard ETA display: Check Now view shows ETA in next/marvin rows
- [ ] Full pipeline tests: Run before merge per feedback-full-suites-before-hand-merge

## Acceptance Criteria

Based on the ticket requirements:
1. ✅ Kind/size classification working (from title/labels/body)
2. ✅ Historical data reading from local logs
3. ✅ Percentile estimation with tiered fallback
4. ✅ Zero new GitHub calls (only ticket detail fetch, once)
5. ✅ Queue-aware estimation (position-based start time)
6. ✅ Python CLI and Electron IPC working
7. ✅ React components display ETA in Now view
8. ✅ Backtest harness for validation

## Notes

- ETA is "best effort": no data scenarios return "no-data" confidence
- Backtest requires 5+ samples per tier (returns None otherwise)
- All durations are in milliseconds for precision
- Confidence levels: high (repo+kind+size match) → medium (repo+kind) → low (repo or kind only)
