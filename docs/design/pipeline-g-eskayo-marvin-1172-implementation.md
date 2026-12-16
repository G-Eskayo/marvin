# GitHub Traffic Monitoring — Implementation Summary

**Status**: Complete (12/12 tasks implemented)

## Overview

GitHub repository traffic monitoring system tracks views, clones, referrers, and popular paths from GitHub's API, displaying them in the Metrics tab's new Repository Traffic section. Daily fetches store data in an append-only JSONL ledger with idempotent daily overwrites. Configuration lives in `~/.agents/instance/config/traffic.json`.

## Implemented Components

### 1. Core Library (`lib/github_traffic.py`)
- **Config loader**: reads repos and launch moments from instance config
- **API fetcher**: per-repo traffic fetch via `bin/gh api`, classifying outcomes (200/202/403/404/non-JSON/errors)
- **JSONL ledger**: `~/.claude/logs/github-traffic.jsonl`, keyed by (device, repo, date), idempotent daily overwrites with fcntl locking
- **`run_daily_traffic()`**: single-flight entry point with per-repo isolation (one failure never blocks another)
- **`report()`**: builds dashboard summary (time series per repo + launch moments)
- **Account check interface**: writes state file for accounts monitor

### 2. Accounts Integration (`lib/accounts.py`)
- **`check_github_traffic_access()`**: reads last-run timestamp from state file
- **Account entry**: "github-traffic-access" (optional, low priority, no alerts)

### 3. Job Catalog (`lib/job_catalog.py`)
- Entry: runs on Mini, feeds ns1 goal, reports to state file, consumed by Metrics tab

### 4. Job Definition (`config/jobs/github-traffic.json`)
- Daily 02:15 UTC calendar schedule (low priority)
- Portable job definition following tidy-agent.json shape

### 5. Electron Handler (`dashboard/electron/main/github_traffic.js`)
- `getGithubTrafficReport()`: builds report via Python CLI
- 60-second cache with TTL and inflight deduplication
- Graceful error handling (keeps last good report)

### 6. Electron Integration
- **main/index.js**: imports handler, registers `metrics:githubTraffic` IPC
- **preload/index.js**: exposes `window.api.metrics.githubTraffic()` to renderer

### 7. UI Component (`dashboard/src/components/GithubTrafficCard.jsx`)
- Per-repo stats cards (views, clones, stargazers)
- Last 14 days activity table
- Graceful empty/error states

### 8. Dashboard Integration (`dashboard/src/components/MetricsPage.jsx`)
- New "Repository traffic" section in SECTIONS array
- Separate loading state and render path
- Traffic data loaded independently from usage metrics

### 9. Tests
- **`lib/tests/test_github_traffic.py`** (20+ tests):
  - Config loading (missing, valid)
  - Outcome classification
  - Ledger append and idempotent overwrites
  - Report building with time series
- **`lib/tests/test_accounts.py`** additions (3 tests):
  - Missing state → not_set_up
  - Valid state → works
  - Damaged state → failed

### 10. Documentation
- **CONTEXT.md**: glossary entry for "GitHub traffic ledger" with config details
- **docs/examples/traffic.json**: example configuration showing repos and launch moments

## Configuration

Place at `~/.agents/instance/config/traffic.json`:

```json
{
  "repos": [
    "owner/repo1",
    "owner/repo2"
  ],
  "launch_moments": [
    {
      "date": "2026-01-15",
      "event": "major release",
      "description": "v1.0.0"
    }
  ]
}
```

**repos**: required list of "owner/repo" strings  
**launch_moments**: optional annotations for traffic charts

## Data Flow

1. **daily_traffic job** (Mini, 02:15 UTC):
   - Fetches traffic for each configured repo via `bin/gh api`
   - Appends (device, repo, date) entries to JSONL ledger
   - Writes state file: `~/.claude/logs/github-traffic-state.json`

2. **accounts check** (every 15 min):
   - Reads state file → "works" if recent, "not_set_up" if missing, "failed" if corrupt

3. **Metrics tab**:
   - Calls `window.api.metrics.githubTraffic()`
   - Runs `lib/github_traffic.py` report builder
   - Renders time series per repo + launch moment markers

## Outcomes Handled

- **200**: success (data included)
- **202**: deferred (rate limited; will retry tomorrow)
- **403**: forbidden (insufficient permissions)
- **404**: not-found (repo doesn't exist or isn't public)
- **non-JSON**: API returned invalid JSON
- **timeout/error**: subprocess error; job isolates failures per-repo

## Ledger Structure

Each line is one JSON object:

```json
{
  "device": "device-id",
  "repo": "owner/repo",
  "date": "2026-01-15",
  "at": "2026-01-15T02:30:00+00:00",
  "views": {"status": "success", "count": 100, "uniques": 50, "data": [...]},
  "clones": {"status": "success", "count": 10, "uniques": 5, "data": [...]},
  "referrers": {"status": "success", "data": [...]},
  "paths": {"status": "success", "data": [...]},
  "stargazers_count": 1000
}
```

Idempotent overwrites by (device, repo, date) key — same-day reruns replace previous entries.

## GitHub API Retention

GitHub retains traffic data for 14 days. Gaps beyond that window are marked honestly in the ledger (missing entries, not filled with zeros). The report builder handles sparse data gracefully.

## Next Steps (Beyond This Implementation)

- Add launch moment display on charts (visual markers at specified dates)
- Extend to track issues, PRs, releases (additional GitHub traffic dimensions)
- Integrate traffic anomaly detection (spikes, trends)
- Cross-repo comparisons (relative traffic share)
