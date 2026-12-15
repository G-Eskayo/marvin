Now I have the full picture. Here's the plan.

## North-star fit

**Reuses before adding anything new:**
- `lib/site_demo.py` (`check_bind`, `Handler(http.server.SimpleHTTPRequestHandler)`, `make_server`, `serve`) — the existing restricted-bind local static-file server pattern, already launchd-managed. The new map server is the same shape, simplified to a single hard-coded `127.0.0.1` bind (no tailnet case to support).
- `brain-map/DesktopLive/Recovery.swift`'s `Liveness`/#176 stall-detection loop — already reloads any webView whose page stops drawing after `livenessLimit` (20s). A failed/stuck "map server down" load never calls `window.renderFrame`, so it naturally stalls and gets retried by the *existing* timer. No new retry/backoff timer is added.
- `brain-map/launchd/com.marvin.desktoplive.plist` (`KeepAlive`, `ThrottleInterval`) as the template for the new `com.marvin.map-server.plist`.
- `brain-map/install.sh`'s existing unload-before-reinstall + bootstrap block, extended rather than duplicated, to satisfy "installed on both Macs by the existing install script" literally.
- `brain-map/DesktopLive/Activity.swift` / `EventLog.swift`'s split of pure, testable logic out of `main.swift` — the new URL/HTML-building logic goes in its own pure file (`MapServer.swift`) for the same reason: `main.swift` itself isn't unit-tested.

**Simplest sufficient approach:** DesktopLive's sidecar data (`activity.jsonl`, `tree-data.json`, `work.json`) is already read directly off disk by Swift and pushed into the page via `evaluateJavaScript` — `template.html` doesn't fetch any of it itself in wallpaper mode (`pollActivity` is gated by `!WALLPAPER`). So switching the *page load* from `loadFileURL` to `http://127.0.0.1:<port>/index.html?wallpaper=1` is the only change needed on the consumption side; the live-update channel is untouched. This keeps the change to exactly what the acceptance criteria ask for (serve the page over HTTP, detect/show down, recover without an app restart) rather than also migrating live events to SSE, which ADR 0049 describes as part of the larger map-server vision but which issue #178's own acceptance criteria don't require (see Decision below).

**Resource cost:** one extra always-on process (a Python `ThreadingHTTPServer`, same footprint class as `site_demo.py`'s), one extra launchd job. No new timers, no new polling loop, no SSE infrastructure yet.

**User capability:** this is infrastructure (closes the file:// / #136 risk class ADR 0049 flagged); it doesn't change what Gil does, only makes the wallpaper fail loudly and recover instead of going silently black.

## Decisions

## Decisions
<!-- marvin:decisions -->
### live-data-scope: Should this ticket also move the live-update channel (activity.jsonl/tree-data.json/work.json polling) onto the HTTP server, or keep it on direct file reads for now?
- [x] A: Keep it as direct file reads (today's mechanism, unchanged) — #178 only moves the *page load* to HTTP. SSE/live-data-over-HTTP becomes its own later ticket under ADR 0049.
- [ ] B: Migrate it now too — DesktopLive fetches `activity.jsonl`/`tree-data.json`/`work.json` over the same HTTP server instead of reading them off disk directly.

## Tests to write first

No "How we'll try to break it" section exists on #178, so this list is derived from the generic misuse categories plus this feature's own failure modes.

**`brain-map/tests/test_map_server.py`** (mirrors `lib/tests/test_site_demo.py`'s "real git and a real HTTP server" style — a real socket, not mocked):
1. `make_server` binds literally to `"127.0.0.1"` — `server_address[0] == "127.0.0.1"`; there is no code path that can widen it (no bind-ip argument at all).
2. Static serving: `/index.html` and other brain-map files (e.g. `tree-data.json`) serve their real bytes; a missing file is a clean 404, not a crash.
3. A folder with no `index.html` is a 404, not a directory listing (don't leak the file tree).
4. Path traversal (`/../../etc/passwd`, `/%2e%2e/...`, `//etc/passwd`) never serves anything outside the brain-map directory.
5. Only GET/HEAD succeed; POST/PUT/DELETE get 501.
6. Two concurrent GETs both succeed (ThreadingHTTPServer under real concurrent load, not a single-threaded stand-in).
7. An absurdly long request path doesn't crash the handler (malformed/huge input).
8. A file with its permission bits removed (`chmod 0o000`) is served as a clean error, not an unhandled exception that kills the process.
9. Starting a second server on a port already bound by the first raises `OSError` (`EADDRINUSE`) rather than silently rebinding elsewhere or widening the bind address.
10. Responses carry `Cache-Control: no-cache` (a stale wallpaper page is a worse failure mode than a slightly slower load).

**`brain-map/DesktopLive/tests/MapServerTests.swift`** (plain-assert style, run via `test.sh`, mirrors `RecoveryTests.swift`):
11. `mapServerURL(port:)` builds `http://127.0.0.1:<port>/index.html?wallpaper=1` for several ports (bad/edge: port 0, a 5-digit port) — never a file:// URL.
12. `mapServerDownHTML()` contains a human-readable "map server" / "down" marker and references no external resource (`<script src=`/`<link `/`http`) — a dark fallback that can't itself fail to load.

**Recovery/liveness reuse, exercised with the real pattern already proven for #176 (`RecoveryTests.swift`) — extended, not duplicated:**
13. A window whose load never completes (map server down from the start) is "stalled" at `Liveness`'s existing `limit` and gets a repeat `load()` call — i.e. the existing stall detector is the retry mechanism; confirm it doesn't need a second, competing timer.
14. Per-window independence: two windows (two screens), one server-down and one serving fine, are judged independently (already covered generally by existing `Liveness` keying on a per-window key — add one assertion for this exact "one up, one down" mix if not already implied).

**Installer idempotence (manual check, matching the fact that `install.sh` itself has no automated test today — same as the existing DesktopLive install block):**
15. Running `install.sh` twice must not leave two `com.marvin.map-server` launchd jobs or a port double-bind — the script must `bootout` the existing job before `bootstrap`, mirroring the existing DesktopLive unload-before-reinstall lines.

## Task List

1. **`brain-map/map_server.py`** — new file: `DEFAULT_PORT = 8488` (free; checked against every port already in use in this repo: 7878/7879/7881/8487/9222/9555), `BIND = "127.0.0.1"` hard-coded (no parameter to widen it), a `Handler(http.server.SimpleHTTPRequestHandler)` subclass copying `site_demo.py`'s no-directory-listing / no-cache / X-Content-Type-Options behavior, `make_server(directory, port)` → `ThreadingHTTPServer`, `serve(port)`, and a tiny `serve` CLI entry point. Serves the `brain-map/` directory as-is (so `index.html`, `vendor/*`, and the sidecar JSON/JSONL all become reachable over HTTP, satisfying "serves the map page and its data").
2. **`brain-map/tests/test_map_server.py`** — the 10 server tests above, written before/alongside `map_server.py` per TDD.
3. **`brain-map/launchd/com.marvin.map-server.plist`** — new file, modeled on `com.marvin.desktoplive.plist` (`RunAtLoad`, `KeepAlive: true`, `ThrottleInterval: 10`, its own `StandardOutPath`/`StandardErrorPath` under `~/.claude/logs/map-server*.log`), `ProgramArguments` invoking `~/.agents/venv/bin/python ~/.agents/brain-map/map_server.py serve`.
4. **`brain-map/install.sh`** — extend (don't duplicate) the existing unload/copy/bootstrap block to also install `com.marvin.map-server.plist`, with its own bootout-before-bootstrap so a re-run is idempotent (satisfies "installed on both Macs by the existing install script").
5. **`brain-map/DesktopLive/MapServer.swift`** — new pure file (no AppKit/WebKit import): `mapServerURL(port: Int) -> URL`, `mapServerDownHTML() -> String`. Port literal matches `map_server.py`'s `DEFAULT_PORT` (duplicated constant across the two languages — consistent with how `7878` etc. are already duplicated across this repo's JS/Python files; no shared-port-constant file exists to centralize it in).
6. **`brain-map/DesktopLive/DesktopLive/tests/MapServerTests.swift`** — tests 11–12 above, written before wiring `MapServer.swift` into `main.swift`.
7. **`brain-map/DesktopLive/test.sh`** — add the `MapServerTests.swift` compile/run step and include `MapServer.swift` in the `main.swift` typecheck line.
8. **`brain-map/DesktopLive/main.swift`**:
   - Add `var attemptingMapServer: [UInt32: Bool] = [:]` (per-window, mirrors the existing `drawState` dict).
   - `load(_:)`: replace `webView.loadFileURL(fileURL, allowingReadAccessTo: readAccessDir)` with `webView.load(URLRequest(url: mapServerURL(port: mapServerPort)))`; set `attemptingMapServer[webView.displayID] = true` before issuing it. Keep `liveness.start(...)` unchanged (this is exactly what makes the existing #176 stall/retry loop also serve as the down-server retry loop).
   - `webView(_:didFail:)` / `didFailProvisionalNavigation`: when `attemptingMapServer[webView.displayID] == true`, log a new `"map-server-down"` event (screen + error) in addition to the existing `"page-load-failed"` line, set `attemptingMapServer[id] = false`, and `webView.loadHTMLString(mapServerDownHTML(), baseURL: nil)`.
   - Keep the existing `fileExists` guard at startup (it's still meaningful: if `index.html` isn't on disk, the server has nothing to serve either).
9. **`brain-map/install.sh`**: update the `swiftc -O main.swift EventLog.swift Recovery.swift Activity.swift ...` build line to include `MapServer.swift`.
10. **`brain-map/template.html`**: update the stale comment at line 256–260 ("this page loads via file:// ... no guaranteed network") to reflect that it now loads over local HTTP from the map server, keeping the still-true rationale (no CDN dependency; a down server shouldn't blank the wallpaper — it shows the fallback frame instead).
11. Resolve the `live-data-scope` Decision before closing: if **B** is chosen, file it as scope addition to this same work (not silently done); if **A** (default narrow reading), no further code change needed beyond what's listed above.
12. Manual verification pass (can't be automated in this harness): build via `install.sh` on one Mac, confirm `curl http://127.0.0.1:8488/index.html` works and `curl http://<LAN-ip>:8488/` fails/refuses; `launchctl kickstop` the map-server job and confirm the wallpaper shows the down frame within one failed load and the event log gets a `map-server-down` line; restart the job and confirm the wallpaper recovers within ~20s with no DesktopLive restart; re-run `install.sh` and confirm only one `com.marvin.map-server` launchd entry exists afterward.