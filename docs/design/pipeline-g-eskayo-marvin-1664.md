I now have enough to write the full plan.

## North-star fit

**Reuses before adding anything new:**
- `dashboard/electron/main/refresh_server.js` (`createRefreshServer`/`handleShow`): the exact local-only, loopback-bound, JSON-POST-route plumbing `/show` already uses (content-type + no-Origin/Referer check, body-size cap, `startRefreshServer(... host:'127.0.0.1' ...)` in `index.js:1463`). `/capture` is a second route through the same server, not a new listener — I'll factor the shared JSON-POST handling (`handleShow`'s reply/size-cap/parse loop) into one helper both `/show` and `/capture` call, instead of copy-pasting it.
- `dashboard/electron/main/show.js` + `show_window.js` + `lib/marvin_show.py`: the full existing analog for "CLI → local dashboard endpoint → plain-words answer, dashboard-not-running fallback, says what happened." `marvin_capture.py` imports `dashboard_bundle_id()`/`launch_dashboard()` straight from `marvin_show.py` (same `~/.agents/lib` path) rather than duplicating them.
- `dashboard/electron/main/dev_site_chrome.js`: the precedent for a macOS-permission failure message ("plain words, names the System Settings pane"). For Screen Recording specifically, Electron exposes a direct check — `systemPreferences.getMediaAccessStatus('screen')` (confirmed in `dashboard/node_modules/electron/electron.d.ts:12226`) — so `/capture` doesn't need `dev_site_chrome.js`'s AppleScript-error-sniffing; it reuses the *shape* of the message, not the mechanism.
- `~/.agents/lib/health_checks.py` `default_checks()` (health.js's existing "Vitals/Health shows it as a check" pattern, e.g. `check_gh_gate`, `check_graphify_fresh`): add one more `("capture:permission", ...)` tuple — no new aggregation machinery.
- Electron's `desktopCapturer.getSources({types, thumbnailSize})` (confirmed shape in `electron.d.ts:7095-7132`, Electron ^30 already a dependency) does the actual pixel capture through the *app's* Screen Recording grant — no new npm dependency.

**Why simplest sufficient:** the dashboard already runs exactly one local HTTP server for exactly this kind of request (`marvin show`); `/capture` is one more route on it, not a new server, new app, or new permission-check mechanism. The CLI is a thin wrapper mirroring `marvin-show`'s proven retry/launch/fallback shape instead of inventing a new RPC style.

**Resource cost:** one new small JS module pair + one new Python CLI module, reusing existing processes (no new daemon, no new signed helper binary, no new npm package). Capture happens only on request, not polled.

**Phone-OS direction:** neutral-to-positive — any session/helper anywhere can now get a real screenshot without depending on which terminal launched it, which is a step toward "reachable from anywhere, works the same everywhere."

**User capability:** this is pure infrastructure for sessions/helpers, not something Gil interacts with directly — it removes a recurring manual chore (restarting WezTerm to re-grant permission) rather than taking over any judgment call of his. No north star argues against it.

**Open gap found in the ticket's own framing:** `DesktopCapturerSource` (Electron's API for this) has **no owning-app field** — only `id`, `name` (the macOS window title), `thumbnail`, `display_id`, `appIcon`. So `--app <name>` cannot be resolved to one exact OS window the way `--title` can; this is flagged below as Decision `app-match` rather than guessed silently.

## Tests first

**JS (vitest, `dashboard/test/`):**
1. `capture.test.js` — pure request parsing/validation (mirrors `show.test.js`'s treatment of `parseShowRequest`):
   - rejects a body that is not JSON / not an object
   - rejects when none of `window`(by title)/`app`/`rect`/`screen` is given
   - rejects a malformed `rect` (negative/zero width or height, non-numeric, huge value past screen bounds)
   - rejects an `out` path that isn't absolute, or that escapes into a disallowed folder (reuse `checkShowPath`'s shape of test, not its folder list)
   - given several window-type sources whose `name` matches `--title` (ambiguous), picks the same one every time (front-most/lowest-id — whichever rule is chosen) and the response says which window ("Picked \"X\" (there were 2 others matching)")
   - given zero matching sources, returns a plain-words "not found" error, never a synthesized blank result
   - given a `screen` index that doesn't exist (e.g. `--screen 5` on a 2-screen Mac), plain-words error
2. `capture_window.test.js` (Electron glue, Electron injected like `show_window.js`'s `createShowWindows`):
   - `systemPreferences.getMediaAccessStatus('screen') !== 'granted'` → `/capture` (and `--check`) returns an error naming "System Settings → Privacy & Security → Screen Recording", never attempts `desktopCapturer.getSources`
   - a window source whose capture produces an all-one-color / zero-size thumbnail (minimized, off-screen, another Space) → explicit error, not a written blank PNG (reuse the `isBlankFrame` idea already proven in `screenshot_capture.js`/`.test.js`, rather than re-deriving it)
   - two `/capture` calls issued concurrently (no shared mutable state between calls; both complete and write distinct `out` files correctly) — this is the "two captures at once" break-it case
   - a capture whose `out` write fails (e.g. ENOSPC/permission) surfaces that as a plain-words error, not a silent partial file
   - `rect` capture crops the full-screen frame correctly at the screen's real pixel size (not the default low-res thumbnail), including a rect at the screen's edge
3. `refresh_server.test.js` additions (mirrors the existing `/show`-route tests):
   - `POST /capture` with a browser-shaped request (an `Origin` header, or non-JSON content-type) is refused (403), same rule as `/show`
   - `POST /capture` oversized body → 413, same cap
   - a GET on `/capture` → 404
   - `onCapture` not supplied (older build / disabled) → 404, not a crash

**Python (`lib/tests/test_marvin_capture.py`, mirrors `test_marvin_show.py`):**
4. dashboard unreachable (`post` returns `None`) and `--no-launch` → falls back to `screencapture`, and the CLI's own output says `"used: screencapture"` (ticket: "says which one it used")
5. dashboard was running but the connection drops mid-request (simulated `ConnectionError`/`TimeoutError` from `post`) → same fallback path, same "which one it used" message — the "MARVIN app restarting mid-capture" break-it case
6. dashboard reachable and answers 200 → returns the PNG path from the body, never shells out to `screencapture`
7. dashboard reachable but answers non-200 with a `reason` (e.g. permission denied) → that plain-words reason is surfaced verbatim, no silent fallback to `screencapture` (a "the dashboard is running but the permission is missing" situation must not be papered over by a fallback that would hit the exact same permission wall)
8. `--check` with the dashboard unreachable → says "can't check: the app isn't running" (not "denied" — don't claim a negative you didn't observe)
9. bad/empty/huge `--rect` string (`"a,b,c"`, `""`, `"-1,0,10,10"`) rejected before any network call, plain-words
10. two concurrent `marvin-capture` invocations (subprocess-level, via a fake `post`) don't share mutable state / clobber each other's `out` argument

**Python (`lib/tests/test_health_checks.py` addition):**
11. `check_capture_permission()`: `granted` → green; `denied` → red naming the Settings pane; dashboard not running → yellow (degraded, not a failure) with a clear "couldn't check" detail, never crashes the whole sweep (reuses `guarded()`'s existing never-raise contract).

Misuse not explicitly in the ticket's list that the above also covers: huge/malformed `rect` input (3, 9), empty title string (1), permission denied vs. app-not-running distinguished so neither is misreported as the other (4 vs 7 vs 8), write failure on `out` (part of 2's suite), wrong-permission machine state surfaced rather than silently degraded (7, 11).

## Decisions

## Decisions
<!-- marvin:decisions -->
### app-match: `--app <name>` has no exact OS-window attribution (Electron's DesktopCapturerSource carries no owner-app field) — how should it resolve a window?
- [ ] A: Title-only — `--app` is just a "this app must be running" sanity check; the actual window is whichever on-screen window's title matches `--title` (required whenever `--app` is given without an exact single window)
- [ ] B: Add a small native/AppleScript lookup (e.g. `osascript`/System Events, reusing `dev_site_chrome.js`'s automation pattern) to map window title → owning app, so `--app` alone (no `--title`) can pick that app's frontmost window
- [ ] C: Require `--title` whenever more than one window could match; `--app` alone with multiple windows is a plain-words error naming all candidate titles, never a guess

### screencapture-fallback-scope: when the MARVIN app isn't running, should the CLI's `screencapture` fallback attempt a window/app/title capture at all, given plain `screencapture` hits the same per-terminal Screen Recording bug this ticket exists to fix?
- [ ] A: Fallback only for `--rect`/`--screen`/full-screen; `--app`/`--title` with the app down is a plain-words error ("start the MARVIN app to capture a specific window") rather than a likely-to-fail `screencapture` attempt
- [ ] B: Attempt `screencapture` for every capture kind including by-window, accepting it may still fail with the original permission error in that terminal, as long as the CLI says which path it took

### window-pick-rule: when several on-screen windows match `--title`, which one is picked predictably?
- [ ] A: Front-most (first in `desktopCapturer`'s z-order-sorted list)
- [ ] B: Lowest window id
- [ ] C: Most recently focused (requires extra lookup; see app-match option B)

## Task List

1. **`dashboard/electron/main/capture.js`** (pure logic, mirrors `show.js`): `parseCaptureRequest(body)` → `{ok, req}`/`{ok:false, reason}` for `{title?, app?, rect?, screen?, out}`; `pickSource(sources, req)` → deterministic selection + "picked X of N matches" note; rect bounds validation.
2. **`dashboard/electron/main/capture_window.js`** (Electron glue, mirrors `show_window.js`'s dependency-injected factory style): `createCapture({desktopCapturer, systemPreferences, screen, writeFile})` exposing `handle(body)` (full flow: permission check → `getSources` → `pickSource` → crop if `rect` → PNG encode → write `out`) and `checkPermission()`.
3. **`dashboard/electron/main/refresh_server.js`**: extract the shared JSON-POST-route handling out of `handleShow` into a small reusable helper; add a `/capture` route taking `onCapture`, same `showAllowed`/size-cap rules.
4. **`dashboard/electron/main/index.js`**: construct the capture module and wire `onCapture: (body) => capture.handle(body)` into the existing `startRefreshServer(...)` call.
5. **`~/.agents/lib/marvin_capture.py`** (mirrors `marvin_show.py`): arg parsing (`--app`, `--title`, `--rect`, `--screen`, `--check`, positional `out`), `post_capture`/`deliver`-style POST with dashboard-not-running and mid-request-drop fallback to `screencapture`, importing `dashboard_bundle_id`/`launch_dashboard` from `marvin_show`.
6. **`~/.agents/bin/marvin-capture`**: one-line bash exec wrapper, identical shape to `~/.agents/bin/marvin-show`.
7. **`~/.agents/lib/health_checks.py`**: `check_capture_permission()` (shells to `marvin-capture --check` with a short timeout) + one new entry in `default_checks()`.
8. Write and pass all tests listed above (JS via vitest in `dashboard/`, Python in `lib/tests/`) before/alongside each implementation step per TDD.
9. Update `docs/agents/showing-things.md`'s neighborhood or add a short `docs/agents/screen-capture.md` documenting the `/capture` contract and `marvin-capture` usage for other sessions/helpers to find (optional polish, only if time remains — not required by acceptance criteria).