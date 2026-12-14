## North-star fit

**Existing attempt found in history, not yet merged.** Commit `4a9b3980` on this exact branch (`pipeline/g-eskayo/marvin#1664`, orphaned after the pipeline reset the branch to `main` when `gh pr create` failed) already built this ticket almost completely: `dashboard/electron/main/capture.js` + `capture_window.js`, `/capture` on the refresh server, `lib/marvin_capture.py`, `bin/marvin-capture`, `lib/health_checks.py::check_capture_permission`, `docs/agents/screen-capture.md`, and vitest suites. Code review left 5 must-fix findings (quoted in the ticket's comment) and I found two more gaps the review missed while re-reading that commit: the ticket's required `screencapture` fallback is **entirely absent** from `marvin_capture.py` (`deliver()` just returns exit 3 when the dashboard is down — no `subprocess` call to `screencapture` anywhere in the file), and the permission-denied error string (`'Screen capture permission denied'`) never names the System Settings pane, so acceptance criterion 3 fails even though the design doc claimed it was covered. This plan reuses that commit's structure and fixes all 7 problems rather than redesigning from scratch.

**Reuses before adding anything new** (same as the prior attempt correctly identified):
- `dashboard/electron/main/refresh_server.js` (`createRefreshServer`/`handleJsonPost`): `/capture` is one more loopback-only, JSON-POST route on the server `/show` already runs, sharing `handleJsonPost`'s size-cap/parse/reply plumbing — no new listener.
- `dashboard/electron/main/show.js` (`checkShowPath`, `allowedRoots`): its realpath-based "resolve the real path, check it against realpath'd roots, refuse anything a symlink smuggles out" pattern is exactly what fixes review finding capture.js:33-41 (the lexical-only check). I'll reuse its *shape*, not call it directly, since `checkShowPath` requires the target to already exist and `out` doesn't yet.
- `lib/marvin_show.py` (`dashboard_bundle_id`, `launch_dashboard`, `deliver`'s retry-after-launch loop): `marvin_capture.py` keeps importing these instead of duplicating them.
- `dashboard/src/lib/screenshot_capture.js` (`isBlankFrame`): reused to catch a minimised/off-screen/other-Space window's blank thumbnail — the prior attempt's own test-plan said it would reuse this but the shipped `capture_window.js` never calls it. That's a bug fix, not new machinery.
- `lib/health_checks.py` `default_checks()` / `guarded()`-style never-raise contract: one more tuple, no new aggregation code.
- Electron's `desktopCapturer.getSources` + `systemPreferences.getMediaAccessStatus('screen')`: already a dependency (Electron ^30), no new package.

**Why simplest sufficient:** same as before — one more route on the one local server `marvin show` already proved out, a CLI that mirrors `marvin-show`'s shape, no new daemon or signed helper. The fixes below are narrowing/correcting existing logic (realpath, O_NOFOLLOW, ground-truth thumbnail size, a `screencapture` subprocess call), not new subsystems.

**Resource cost:** no new process, no new dependency, no polling — capture happens only on request, same as the prior attempt.

**Phone-OS direction:** neutral-to-positive, unchanged from the prior attempt's analysis: any session/helper gets a real screenshot without depending on which terminal launched it.

**User capability:** pure infrastructure for sessions/helpers; removes a manual chore (restarting WezTerm to re-grant permission) rather than taking over any judgment call of Gil's. No north star argues against it.

## Tests first

JS (vitest, `dashboard/test/`) — building on, not replacing, the prior attempt's suites:
1. `capture.test.js`: all 20 cases already in the prior commit (request parsing, `pickSource`, `validateRect`) stay, **plus**:
   - a symlinked `out` whose target resolves outside the allowed roots is refused, even though the lexical path looks inside `/tmp` (the actual review-finding regression test for capture.js:33-41)
   - a parent directory that is itself a symlink out of the allowed roots is refused
   - the pick-count note for an ambiguous title reports the number of matching windows (not its index among all sources), e.g. `picked "X" (1 of 3 windows titled "X")`
2. `capture_window.test.js`: all 22 existing cases stay, **plus**:
   - `getMediaAccessStatus` returning `'not-determined'` or `'restricted'` is treated as not-granted and returns the plain-words error **without ever calling `askForMediaAccess`** (regression test for capture_window.js:14-20)
   - `--check` (`req.check === true`) never calls `getSources` or `askForMediaAccess` regardless of status — pure read
   - the permission-denied reason string names "System Settings → Privacy & Security → Screen Recording" (acceptance criterion 3, currently failing)
   - capturing a screen whose real display is larger than `getAllDisplays()[0]` (multi-monitor, non-primary bigger) still returns a full-resolution, correctly-cropped image — sourceBounds must come from the actual delivered thumbnail size, not a blind display-bounds calculation (regression test for capture_window.js:44-48,66-82)
   - a source whose `thumbnail` is blank/near-blank (via `isBlankFrame`) returns an explicit "capture is blank (minimised, off-screen, or on another Space)" error and never writes a PNG — the ticket's "off-screen/minimised/another Space" break-it case, untested in the prior attempt
   - writing to an `out` path that already exists (including a pre-existing symlink) is refused, never silently overwritten
   - two concurrent `handle()` calls to two different `out` paths both succeed with distinct correct files (no shared mutable state) — the ticket's explicit "two captures at once" case
   - written PNG file has mode `0600` (screen contents aren't left world-readable)
3. `refresh_server.test.js`: the 4 existing `/capture`-route cases (browser-shaped request refused, oversized body 413, GET 404, missing `onCapture` 404) stay as regression coverage.

Python (`lib/tests/test_marvin_capture.py`):
4. dashboard unreachable + `--no-launch`, requesting full-screen/rect → **falls back to `screencapture`** (subprocess actually invoked, asserted via injected `run`) and output says `"used: screencapture"` — this is new: the prior attempt's ticket requirement was never implemented.
5. dashboard unreachable + `--no-launch`, requesting `--app`/`--title` → plain-words error naming "start the MARVIN app to capture a specific window" rather than attempting a `screencapture` that can't target a window (Decision `screencapture-fallback-scope`, Option A, see below)
6. connection drops mid-request (`post` raises/returns `None` after dashboard was reachable moments earlier) → same fallback path as case 4/5, with "which one it used" stated (the "MARVIN app restarting mid-capture" case)
7. dashboard reachable, 200 → returns the PNG path from the body, never shells out
8. dashboard reachable, non-200 with a `reason` (permission denied) → that reason surfaced verbatim, no fallback attempted (must not paper over a real permission wall with a doomed retry)
9. `--check` with dashboard unreachable → "can't check: the app isn't running" (not "denied")
10. bad/empty/huge `--rect` string (`"a,b,c"`, `""`, `"-1,0,10,10"`) rejected before any network call
11. two concurrent `marvin-capture` invocations (subprocess-level, fake `post`) don't share mutable state or clobber each other's `out`
12. missing `marvin_capture.py` itself → `check_capture_permission()` in `lib/health_checks.py` reports a distinct "script not found" result, never "permission denied" (regression test for health_checks.py:2108-2121's exit-code collision)

Python (`lib/tests/test_health_checks.py` addition):
13. `check_capture_permission()`: granted → green; denied → red naming the Settings pane; dashboard not running → yellow with a clear "couldn't check" detail; script missing → yellow/red distinct from denied (12 above, scoped to the health-checks module itself as well as the CLI).

Misuse not explicitly in the ticket's list that the above also covers: symlink/path-traversal attack on `out` (1), huge/malformed `rect` (10), write-target collision/pre-existing file (2's suite), world-readable screen contents (2's suite), stale permission-check state vs. real-time state (3's dashboard-not-running case already existed; kept), a person's mistake of a title matching nothing or several things (existing cases, kept).

## Decisions

## Decisions
<!-- marvin:decisions -->
### app-match: `--app <name>` has no exact OS-window attribution (Electron's `DesktopCapturerSource` carries no owning-app field). This plan implements Option A now (title-matching, with the docs corrected to say so) so the feature ships; pick whether that should change.
- [ ] A: Keep title-only — `--app` is a "this app's window must be literally titled that" match (same mechanism as `--title`); `docs/agents/screen-capture.md` says so plainly instead of claiming true app attribution
- [ ] B: Add a small `osascript`/System Events lookup (mirroring `dev_site_chrome.js`'s automation pattern) to map window title → owning app, so `--app` alone can pick that app's frontmost window even when its title differs from the app name
- [ ] C: Drop `--app` entirely until B is built; document only `--title`

### screencapture-fallback-scope: this plan implements Option A now (the only one that can't fail for a reason this ticket doesn't exist to fix) so the required fallback actually ships.
- [ ] A: Fallback only for `--rect`/`--screen`/full-screen; `--app`/`--title` with the app down is a plain-words error ("start the MARVIN app to capture a specific window")
- [ ] B: Attempt `screencapture` for every capture kind including by-window, accepting it may still fail with the exact permission error this ticket exists to fix, as long as the CLI says which path it took

### window-pick-rule: this plan implements Option A now (matches the prior attempt's actual behavior, `desktopCapturer`'s own list order, which is z-order-ish) — confirm or change.
- [ ] A: Front-most (first in `desktopCapturer`'s returned order)
- [ ] B: Lowest window id
- [ ] C: Most recently focused (requires the lookup from `app-match` option B)

## Task List

1. **Recover the base**: `git cherry-pick`/manually re-apply commit `4a9b3980`'s files onto this branch (it currently has none of them — the branch was reset to `main`), so the fix work in steps 2-7 has something to fix rather than rewriting from a blank page.
2. **`dashboard/electron/main/capture_window.js` — permission check**: remove the `askForMediaAccess('screen')` branch from `checkPermission()` entirely; it becomes a pure `getMediaAccessStatus` read (`granted` → ok, anything else → the not-granted error naming "System Settings → Privacy & Security → Screen Recording"), used identically by `--check` and real captures. `handle()` never calls `getSources` unless `checkPermission()` returned ok.
3. **`capture_window.js` — multi-display + blank-frame fix**: request `getSources`' `thumbnailSize` sized to the largest display across `screen.getAllDisplays()` (not `[0]` alone); after picking a source, derive `sourceBounds` from `source.thumbnail.getSize()` (ground truth) rather than a separately-computed display-bounds guess; before encoding, run `isBlankFrame` (imported from `dashboard/src/lib/screenshot_capture.js`) on the thumbnail's raw bitmap and return a plain-words "capture is blank" error instead of writing a PNG when it's true.
4. **`capture_window.js` — write safety**: write with `fs.writeFile(out, buf, { flag: <O_CREAT|O_WRONLY|O_EXCL|O_NOFOLLOW>, mode: 0o600 })` so an existing file or a symlinked target is refused atomically (no TOCTOU window), not silently followed/overwritten.
5. **`dashboard/electron/main/capture.js` — path validation fix**: in `parseCaptureRequest`, resolve `out`'s parent directory with `realpathSync` (refuse if it doesn't exist) and check *that* real path against realpath'd `allowedRoots`, mirroring `show.js`'s `checkShowPath` approach, instead of the current lexical `path.resolve` prefix check.
6. **`capture.js` — pick-note wording**: for `--app`/`--title` matches, report the count of matching windows in the note (`"X" (1 of 3 windows titled "X")`) instead of the match's index among all sources.
7. **`docs/agents/screen-capture.md`**: correct the `--app` description to say it matches the window's title, not the owning app, and link the `app-match` decision above.
8. **`lib/health_checks.py` — missing-script fix**: `check_capture_permission()` checks `Path(capture_script).exists()` before `subprocess.run`, returning a distinct result when it's missing (never collides with the real `--check` exit code 2 for "permission denied").
9. **`lib/marvin_capture.py` — implement the missing `screencapture` fallback**: in `deliver()`, when `post()` returns `None` (dashboard unreachable even after the launch-and-wait loop), build and run a `screencapture` subprocess per Decision `screencapture-fallback-scope` Option A (full-screen/rect only; `--app`/`--title` without the dashboard is a plain-words error naming "start the MARVIN app"), and have the CLI's printed/`--json` output say `"used: screencapture"` vs `"used: dashboard"`.
10. Write and run every test in the "Tests first" list (new regression tests before each fix lands, per TDD), both `dashboard/` vitest and `lib/tests/` pytest, before committing any of steps 2-9.
11. Re-run the full pytest + vitest suites (not just the affected files) before opening the PR, per the "full suites before a hand-merge" rule, and update `docs/design/pipeline-g-eskayo-marvin-1664.md` / `-tasks.md` to reflect this corrected plan rather than the stale prior one.
12. Open the PR with the Decisions section above intact (unanswered, not pre-ticked) and name the review findings this round fixes, so the merge gate's re-review has a clear diff to check against the quoted comment.