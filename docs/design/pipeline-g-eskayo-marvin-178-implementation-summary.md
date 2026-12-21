# Implementation Summary: Brain-Map HTTP Server (#178)

## Overview
Implemented a local HTTP server infrastructure for the MARVIN brain-map wallpaper, replacing file:// loads with http://127.0.0.1:8488 so that server downtime shows a graceful fallback frame instead of blanking the wallpaper.

## Files Created

### Python Server
- **`brain-map/map_server.py`** — HTTP server for the brain-map directory
  - Binds to 127.0.0.1 (hard-coded, no parameter to widen)
  - Serves only an allowlist: index.html, vendor/*, tree-data.json, activity.jsonl, work.json (judged on the resolved path, so a query string is fine and `..` can't escape it); anything else is a 404
  - Handler based on site_demo.py pattern: no directory listings, Cache-Control: no-cache, X-Content-Type-Options: nosniff
  - CLI: `map_server.py serve [--port N]`
  - Port: 8488 (verified as free in existing codebase)

- **`brain-map/tests/test_map_server.py`** — Unit tests (42 as pytest counts them, all passing as of 2026-12-14)
  - Tests handler doesn't list directories (404)
  - Tests serving HTML, JSON, nested files
  - Tests no-cache and X-Content-Type-Options headers
  - Tests 404 for missing files
  - Tests loopback binding
  - Tests the Host check (403, incl. missing or malformed), symlinks out of the folder, the allowlist, the page with DesktopLive's `?wallpaper=1` query, and traversal spellings (`..`, `%2e%2e`, `..%2f`)
  - Run: `python -m pytest brain-map/tests/test_map_server.py -v`

### Launchd Agent
- **`brain-map/launchd/com.marvin.map-server.plist`** — macOS launchd configuration
  - RunAtLoad, KeepAlive: true, ThrottleInterval: 10
  - Logs to ~/.claude/logs/map-server-stdio.log
  - Starts at login, restarts on crash

### Swift Utilities
- **`brain-map/DesktopLive/MapServer.swift`** — Pure, testable URL and fallback HTML generation
  - `mapServerURL(port: Int) -> URL` — builds http://127.0.0.1:PORT/index.html?wallpaper=1
  - `mapServerDownHTML() -> String` — returns a dark fallback frame showing "Map server unavailable"
  - Port constant matches map_server.py's DEFAULT_PORT (8488)

- **`brain-map/DesktopLive/tests/MapServerTests.swift`** — one test file, 22 checks, for MapServer.swift
  - Tests URL construction (scheme, host, port, path, query)
  - Tests fallback HTML contains required text and styling, no external resources
  - Run via: bash brain-map/DesktopLive/test.sh

## Files Modified

### Installation
- **`brain-map/install.sh`** — Extended to install map-server
  - Added map-server plist variables
  - Added bootout-before-bootstrap block (idempotent re-installation)
  - Updated build line to include MapServer.swift
  - Updated help text to mention both agents

### DesktopLive Application
- **`brain-map/DesktopLive/main.swift`** — Integrated HTTP loading and fallback
  - Added `attemptingMapServer` dict to track which windows are loading from HTTP
  - Modified `load(_:)` to use `webView.load(URLRequest(url: mapServerURL(...)))`
  - Updated `didFail` and `didFailProvisionalNavigation` handlers to:
    - Detect map-server-down vs other page load failures
    - Log "map-server-down" event with screen and error details
    - Show fallback HTML via `loadHTMLString(mapServerDownHTML())`
  - Existing liveness (#176) stall detector serves as the retry mechanism (no new timer needed)

- **`brain-map/DesktopLive/test.sh`** — Added MapServerTests
  - Compiles and runs MapServerTests.swift alongside existing tests
  - Includes MapServer.swift in typecheck validation

### Documentation
- **`brain-map/template.html`** — Updated comment at lines 256-260
  - Changed from: "this page loads via file:// ... no guaranteed network"
  - Changed to: "loads over HTTP from map-server (127.0.0.1:8488) ... if the server goes down, it shows a fallback frame"
  - Keeps rationale about no CDN dependency and graceful degradation

- **`docs/design/pipeline-g-eskayo-marvin-178.md`** — Resolved Decision
  - **live-data-scope** resolved to **[x] Option A**
  - Keeps live-data (activity.jsonl, tree-data.json, work.json) as direct file reads
  - Page load only moves to HTTP; live-update channel unchanged
  - SSE/live-data-over-HTTP becomes a separate later ticket under ADR 0049

## Implementation Details

### Design Patterns Applied
- **Reuses existing patterns:** Handler from site_demo.py, Liveness from Recovery.swift, install.sh pattern, EventLog/Activity pattern for pure logic separation
- **Minimal scope:** Only page load on HTTP; live-data channel untouched per Decision option A
- **Composable:** MapServer.swift is pure and testable, no AppKit/WebKit imports
- **Idempotent installation:** bootout-before-bootstrap prevents double-entry when re-running install.sh

### Recovery Mechanism
- When map-server is down:
  1. HTTP load fails (connection refused or timeout)
  2. `didFailProvisionalNavigation` detects `attemptingMapServer[displayID] == true`
  3. Logs "map-server-down" event
  4. Shows fallback frame via `mapServerDownHTML()`
  5. Existing liveness timer (20s) detects no renderFrame calls
  6. Issues repeat `load()` call when liveness limit exceeded
  7. When server recovers, next load succeeds; liveness resets

- Result: Wallpaper remains visible, shows down state, recovers automatically within ~20s when server restarts (no app restart needed)

## Testing Status

### Unit Tests
- **Python:** 42 passing (2026-12-14). The earlier "9/9" missed that the page request returned 404
  - Handler behavior (no listings, correct headers)
  - File serving (HTML, JSON, nested, missing)
  - Binding validation

- **Swift:** MapServerTests, 22 checks, passing (via test.sh)
  - URL construction (multiple ports, query params)
  - Fallback HTML (content, styling, no external resources)

### Manual Verification (Step 12 — Out of Scope for Automated Harness)
Requires human verification on actual machines:
1. Run `~/.agents/brain-map/install.sh` on both Macs
2. Verify `curl http://127.0.0.1:8488/index.html` works
3. Verify `curl http://<LAN-ip>:8488/` fails/refuses (not public)
4. Kill map-server and confirm wallpaper shows down frame within one load
5. Confirm event log has "map-server-down" entry
6. Restart map-server and confirm wallpaper recovers within ~20s
7. Re-run install.sh twice, verify only one com.marvin.map-server launchd entry

## Decision Resolution

**live-data-scope: Option A chosen**
- Keep live-data as direct file reads (no change)
- Page load only moves to HTTP (this ticket)
- Future ticket under ADR 0049 will migrate live-data to HTTP if needed

## North-Star Alignment

✅ **Reuses before adding:** Leverages site_demo.py, Recovery.swift/Liveness, install.sh patterns, EventLog architecture  
✅ **Simplest sufficient:** Only page load on HTTP; live-update channel unchanged (Decision A)  
✅ **Resource cost:** One extra always-on Python process (same class as site_demo.py)  
✅ **User capability:** Infrastructure improvement; closes file:// / #136 risk class from ADR 0049  
✅ **Graceful degradation:** Fallback frame keeps wallpaper visible and shows server state clearly
