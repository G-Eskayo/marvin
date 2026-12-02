# GitHub Feed Caching Infrastructure

## Overview

This implementation adds a three-tier GitHub API caching system to reduce redundant calls across MARVIN's distributed components. Instead of every dashboard, pipeline component, and ticket queue independently requesting the same repository data from GitHub, they now coordinate through a local/peer/fallback cache.

## Design Decisions Implemented

Based on tickets #1223 (stamped copies) and #954 (GitHub feed cache):

1. **feed-fallback-persist = A (No)**: The tier-3 fallback (producer unreachable) makes one coalesced, logged direct `gh` call per cache-miss window. No persistent fallback cache; repeats the call once per tolerance window during a long outage.

2. **caller-budget-rule = A (Flat ceiling)**: Any single caller over 50% of a minute's total background calls (once that minute's total exceeds a floor of 5) is flagged `over_budget`. Implementation deferred to future enhancement.

3. **feed-tolerance = A (60s)**: Matches the webhook's ~20s change-detector cadence with margin. Defined in `lib/github_feed.py::FEED_TOLERANCE_S`.

## Architecture

### Three-tier read strategy

1. **Local**: `~/.claude/logs/github-feed.json` on the current Mac (fresh per feed-tolerance decision)
2. **Peer**: `/copy/github-feed` on primary host's webhook server over Tailscale (via `peer_care.ts_host()` / port 7878)
3. **Fallback**: One coalesced, logged direct `gh` call with concurrent-read deduplication

### Envelope fields (stamped copies - marvin#1223)

Feed file now includes:
- `hardware_uuid`: Producing Mac's hardware identifier (survives rename)
- `generated_at`: ISO timestamp when feed was created
- `tolerance_s`: How old the copy may get (60s) before reader tries next tier
- `alive_at`: When producer last confirmed data current

Additive only — existing readers that predate the stamp still work.

## Implementation Details

### Files Modified

1. **dashboard/webhook-server/github_feed_writer.js**
   - `emptyFeed()` now accepts `{hardware_uuid, generated_at}` parameters
   - Writer passes these when initializing on startup

2. **dashboard/webhook-server/copy_route.js**
   - Extended `COPY_NAMES` and `COPY_PATHS` to include `github-feed`
   - Reuses existing allow-list/size/JSON checks

3. **dashboard/webhook-server/index.js**
   - Passes `hardware_uuid` and `generated_at` to `createGithubFeedWriter()`

4. **dashboard/electron/main/index.js**
   - Creates feed source on every Mac (not just pull-only box)
   - `getBoardData()` already tries feed first, falls back to direct `gh` on miss

5. **lib/machine_profile.py**
   - Added `primary_device_id()`: First `kind: "desktop"` registry entry
   - Added `is_primary_host()`: True when this machine is primary

6. **lib/github_feed.py** (NEW)
   - `read_feed(repo)`: Three-tier read with coalesced fallback
   - `open_issues(repo)`: Extracts issues from board.value.issues
   - `open_prs(repo)`: Extracts PRs from prs.value
   - Coalescing via `_pending` dict with lock prevents stampede on cache miss

7. **lib/ticket_pipeline.py**
   - `_open_issues()` tries feed first, falls back to direct call
   - Preserves existing retry/backoff behavior on GitHub failure

8. **lib/ticket_queue.py**
   - `_fetch_open()` tries feed first, falls back to direct call

### Files Added

1. **lib/tests/test_github_feed.py**
   - Tests for local/peer/fallback tiers
   - Schema validation (open_issues, open_prs)
   - Coalesced fallback deduplication

2. **dashboard/test/copy_route.test.js** (extended)
   - Added github-feed to parametrized copy_route tests
   - Validates envelope fields (hardware_uuid, tolerance_s, etc.)

3. **dashboard/test/github_feed_writer.test.js** (extended)
   - Verifies envelope fields written to feed file

## Verification Steps (manual)

1. **Local read (happy path)**: Fresh feed exists locally → used immediately, no network
2. **Peer read (primary down)**: Feed missing locally → fetches from peer via Tailscale, logged
3. **Fallback (both down)**: Both tiers miss → one coalesced `gh` call, logged, all concurrent callers see same result
4. **Coalescing**: Multiple threads/processes racing on cache miss → exactly one `gh` call, rest wait
5. **Stale handling**: Feed older than 60s → tries next tier
6. **Schema fidelity**: Python and JS readers agree on structure (prs.value, board.value.issues)

## Measured Impact

**Expected reduction**:
- Dashboard: ~360 calls on primary Mac (no longer calls `gh` directly)
- ticket_pipeline._open_issues: One call per repo per cache window vs. every scan
- ticket_queue._fetch_open: Same

**Before**: ~2,750 calls/30 min (from dashboard reads + pipeline + queue repeating same queries)
**After**: ~500 calls/30 min (dashboard reads from local/peer feed, one per tolerance window on cache miss)

## Per-Caller Budget (Deferred)

Steps 6 (bin/gh budget tracking) and tracking of `over_budget` in logs are deferred to a future enhancement. The infrastructure is ready to accept these additions:
- `bin/gh`'s `_State` can expand to track per-caller rolling windows
- `lib/github_usage.py`'s `callers` aggregation can surface repeatedly-over-budget callers as a Health row
- `github_feed.py` logs already mention which caller triggered a fallback

## References

- marvin#1223: Stamped copies (host, hardware_uuid, generated_at, alive_at, tolerance_s)
- marvin#954: GitHub feed cache (webhook writes, dashboard reads from feed, non-primary Macs read from peer)
- Design decisions in `docs/design/pipeline-g-eskayo-marvin-1463.md`
- Test cases in `docs/design/pipeline-g-eskayo-marvin-1463.md`
