Good, that confirms the test file placement convention. I have everything needed to write the plan.

## North-star fit

**Reuses:** the loopback-only JSON endpoint pattern already built and tested for `marvin show` — `dashboard/electron/main/refresh_server.js` `createRefreshServer()`/`handleShow()` (bind to `127.0.0.1`, require `Content-Type: application/json`, refuse any request carrying `Origin`/`Referer` so a same-machine browser tab can't CSRF it, size-capped body). `/capture` is added as a second route on that same server/port instead of opening a new listener — one loopback surface to secure, not two. It also reuses the CLI shape of `~/.agents/bin/marvin-show` → `lib/marvin_show.py` (thin bash wrapper, Python does the work, POSTs JSON to `127.0.0.1:7879`, starts the app if it isn't running, bounded retry) for `marvin-capture` → `lib/marvin_capture.py`; the symlink-safe realpath check in `outbox.js:resolveOutboxPath` for the output-path write guard; and `thumbs.js`'s use of Electron's `nativeImage` for resize/crop (no new image library). The Vitals/Health card is one more tuple in `lib/health_checks.py:default_checks()`, calling a plain Python function — the same shape as `check_gh_gate`/`check_profile_parity`, not a subprocess (see below, this sidesteps the exit-code bug from the last attempt entirely).

**Simplest sufficient approach:** one endpoint, one port, one CLI, no new always-running process and no new npm dependency for the common path (window-by-title, by-app via title-match, rect, full-screen all resolve through Electron's existing `desktopCapturer`/`screen`/`systemPreferences` APIs).

**Where it spends vs. saves:** spends a small amount of new Electron main-process code (capture is a genuinely new capability); saves the recurring cost this ticket exists to kill — a terminal restart (and the WezTerm session inside it) every time macOS's per-terminal Screen Recording grant goes stale.

**Phone-OS fit:** direct — "a chat can see the screen regardless of which process launched it" is exactly the OS-shaped behavior north star 2 asks for.

**More capable, not more passive:** yes — it removes a manual permission dance (re-granting Screen Recording, restarting WezTerm) that taught the user nothing; coaching isn't warranted here, this is pure friction removal (MARVIN self-reliance).

**Prior attempt's review findings are binding requirements this time, not suggestions:**
1. The permission check must never call `systemPreferences.askForMediaAccess('screen')` — that API only supports `'microphone'`/`'camera'`; it throws or no-ops for `'screen'`. `checkPermission()` reads `systemPreferences.getMediaAccessStatus('screen')` only, and the `{check: true}` path never attempts to prompt.
2. Thumbnail/crop bounds must come from the *target display's own* bounds (`screen.getAllDisplays()` matched by `display_id`, including its `scaleFactor`), never hardcoded or taken from display 0 only — fixes wrong-size/letterboxed captures on a secondary or Retina display.
3. The `out` path write must resolve the parent directory's real path, refuse writing through an existing symlink, and write with mode `0600` — closing the `/tmp` symlink-clobber hole.
4. `--app` must not silently claim to match the owning application when it's actually matching window title. This is unresolved — see Decisions below.
5. `lib/health_checks.py` must confirm the capture script/module is actually present before it can report "permission denied"; a missing component and a real denial must never collide on the same exit path. Solved structurally here by not spawning a subprocess for this check at all (see North-star fit above) — there is no exit code to misread.

## Tests (written first)

From "How we'll try to break it":
1. MARVIN app not running → `marvin-capture` falls back to `screencapture` and says so; app running but exits/restarts mid-request → the HTTP request fails cleanly (connection reset), CLI reports a plain-words error, no hang, no partial file left at `out`.
2. A window that's minimized / on another Space / fully off-screen → `desktopCapturer` either can't find it or returns an empty/garbage thumbnail; the handler detects this and returns a plain-words error, never a blank PNG.
3. Two captures issued concurrently (same or different targets) → both complete correctly, no shared mutable state (temp filenames, single-slot cache) lets one clobber the other.
4. A title matching several windows → picks one deterministically (documented rule: frontmost, or z-order index 0) and the response names which window it picked (title + owning app if known).

From the acceptance criteria:
5. Capture by window title → real PNG, correct byte signature, non-trivial size.
6. Capture by `--app` → resolves to that app's frontmost window (per the Decision below) and captures it.
7. Capture by `rect` → output pixel dimensions match the requested rect, cropped from the correct display.
8. Capture by full screen (no selector) → output matches that screen's real resolution × scale factor.
9. MARVIN app installed but Screen-Recording-denied → plain-words error naming "System Settings → Privacy & Security → Screen Recording", and the response/CLI never writes a blank or zero-byte image.
10. The endpoint refuses a request carrying `Origin`/`Referer` (same check as `/show`) and refuses non-JSON content types — i.e., the same-machine-only guarantee is tested the same way `/show`'s is.
11. `marvin-capture --check` reports the real `getMediaAccessStatus('screen')` value and **never** triggers a system prompt (assert `askForMediaAccess` is not called/doesn't exist on the path).
12. Fallback path (`screencapture`) reports `"used": "screencapture"` vs. the app path reporting `"used": "app"`.

Misuse the ticket's list didn't name:
13. Missing/empty body, body with none of `window`/`app`/`rect`/`screen`, or more than one selector at once → rejected with a plain-words error before any Electron capture API is touched.
14. Malformed `rect` (negative/zero width or height, non-numeric fields, rect that doesn't intersect the target display at all) → rejected, never silently clamped into a wrong crop.
15. `out` missing, empty, absurdly long, containing a NUL byte, or with no writable parent directory → rejected with the real `EACCES`/`ENOENT` reason.
16. `out` is (or its parent contains) a symlink pointing outside — write refused, target file byte-for-byte unchanged (regression test for finding #3).
17. Oversized JSON body on `/capture` → `413`, connection doesn't hang (reuses `/show`'s `MAX_SHOW_BODY` pattern/constant, sized appropriately for this route).
18. Wrong HTTP method or wrong path on the same server → `404`/`405`, not routed into capture handling.
19. Capture of a secondary display with a different resolution/scale than the primary → correct pixel size (regression test for finding #2).
20. `check_screen_capture_permission()` in `lib/health_checks.py`: app not running → "not running" (not "denied"); app running and denied → yellow/red with the plain-words reason; app running and granted → green. No case can report "denied" when the real cause is "unreachable."
21. `screencapture` binary missing/unreadable in the fallback path → plain-words error, not a stack trace.

## Decisions
<!-- marvin:decisions -->
### app-match: How should `--app` pick a window?
- [ ] A: Title match only — `--app` is documented and tested as matching the window's *title* text (same mechanism as `--title`), not the owning process. No new dependency. Matches today's Electron `desktopCapturer` API, which exposes window titles but not owning-app names.
- [ ] B: True owning-app match — add a small native window-info dependency (e.g. a `get-windows`/`active-win`-style package) so `--app WezTerm` finds WezTerm's frontmost window regardless of its title text. Extra dependency weight and one more thing to keep working across Electron/macOS upgrades, for more correct semantics.
- [ ] C: Reject bare `--app` (require `--title` alongside it) until B is built — keeps today's code honest about what it can't yet do, at the cost of the acceptance example (`--app WezTerm --title "…"`) still working, but a bare `--app WezTerm` would need to fail instead of quietly doing a title match.
<!-- /marvin:decisions -->

## Task List

1. `dashboard/electron/main/capture_window.js` — pure resolution logic: given `{window|app|rect|screen}` + the Electron APIs (`desktopCapturer.getSources`, `screen.getAllDisplays`, `systemPreferences.getMediaAccessStatus`) injected as parameters (so it's unit-testable without Electron running), picks the target source, reads *its own* display's bounds/scaleFactor (fixes finding #2), captures at native resolution, crops to `rect` if given, and returns `{ok, buffer, width, height, pickedLabel}` or `{ok:false, reason}`. `checkPermission()` here only calls `getMediaAccessStatus('screen')` — never `askForMediaAccess` (fixes finding #1).
2. `dashboard/electron/main/capture.js` — HTTP-facing orchestration: validates the request body (exactly one selector, `out` present and sane), resolves `out`'s parent directory via `realpathSync`, refuses an existing symlink at `out`, writes the PNG with mode `0600` (fixes finding #3), and formats plain-words errors (naming the System Settings pane on a permission denial). Exposes a single `handleCapture(body)` async function.
3. `dashboard/electron/main/refresh_server.js` — add an `onCapture` option and a `/capture` route next to `/show`, reusing `handleShow`'s body-size cap and no-Origin/Referer check (parameterized route name, not a copy-pasted function).
4. `dashboard/electron/main/index.js` — wire `startRefreshServer(..., { onCapture: (body) => handleCapture(body) })` next to the existing `onShow` wiring.
5. `lib/marvin_capture.py` — CLI: `--window/--title`, `--app`, `--rect`, `--screen` (default), `out`, `--check`. POSTs JSON to `127.0.0.1:<port>/capture` (same port/env var as `marvin_show.py`); on connection failure, falls back to `/usr/sbin/screencapture` for screen/rect, and via `osascript`/System Events window-frame lookup + `screencapture -R` for title/app targets, each clearly reporting `"used": "app"` or `"used": "screencapture"`. `--check` sends `{check: true}` and only reports the app's answer — never attempts a capture or a prompt.
6. `~/.agents/bin/marvin-capture` — one-line bash wrapper (`exec ... lib/marvin_capture.py "$@"`), matching `marvin-show`'s wrapper.
7. `lib/health_checks.py` — `check_screen_capture_permission()` (direct Python call into `lib/marvin_capture.py`'s check function, no subprocess, no exit code — structurally removes finding #5's bug class) added to `default_checks()`.
8. `docs/agents/screen-capture.md` — the contract doc (request/response shape, the window-picking rule for a multi-match title, the `--app` semantics per the Decision's answer, the fallback rule, exit codes), in the style of `docs/agents/showing-things.md`.
9. `~/.agents/CLAUDE.md` (or the equivalent "agent skills" table referenced from this repo's `CLAUDE.md`) — one line pointing chats/helpers at `marvin-capture` instead of calling `screencapture` directly, mirroring the existing "Showing Gil things" entry.
10. Tests for all 21 items above: `dashboard/test/capture_window.test.js`, `dashboard/test/capture.test.js`, `dashboard/test/refresh_server.test.js` (extend for `/capture`), `lib/tests/test_marvin_capture.py`, `lib/tests/test_health_checks.py` (extend). One real-capture test guarded to skip where there's no display/no Screen Recording grant (CI).
11. Apply the Decision's answer once Gil picks it (affects `capture_window.js`'s `--app` resolution and `docs/agents/screen-capture.md`'s wording; if B, add the chosen dependency to `dashboard/package.json`).