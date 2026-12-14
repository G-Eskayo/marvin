## North-star fit

- **Reuses:** `isEvidenceCapture(env)` in `dashboard/electron/main/capture_mode.js:6` (the exact same trim-and-equal env-flag pattern already used for the crash guard at `index.js:186`) and the existing `createWindow()` show-on-ready flow at `index.js:392-430` (`show: false` + `ready-to-show` → `mainWindow.show()`). No new window, IPC channel, or polling loop is added. The test style to extend (`test/capture_mode.test.js`, pure env→boolean assertions) and the source-presence test pattern already used in `test/screenshot_capture.test.js:78-97` (regex-matching a script's source instead of booting real Electron) are both reused rather than inventing a new test harness.
- **Simplest sufficient approach:** one new pure helper (`hiddenCapture(env)`) composed from the existing `isEvidenceCapture` plus a new `isEvidenceVisible`, called at exactly three existing call sites (`createWindow`'s options + ready-to-show handler, the module-top guard-install line, and the `focusApp` wiring for `marvin show`). No refactor of `index.js`'s structure.
- **Resource cost:** negligible and scoped — `backgroundThrottling: false` / `paintWhenInitiallyHidden: true` only apply to the throwaway evidence-capture copy (which exits in seconds), never to Gil's real long-running dashboard, so no steady-state cost is added. One extra env check per launch.
- **Phone-OS direction:** not applicable; this is local dev-tooling behavior.
- **User capability:** directly serves north star 3 — removes an unattended process interrupting Gil's flow. Nothing is automated away from him; the capture copy still does exactly what it did, just without stealing the screen.
- **Machine:** runs wherever the dashboard and pipeline already run (the ticket is `claimed:mac-mini`); no new machine dependency.

One implementation-detail call (not ambiguous enough to need Gil's input, stated plainly): I scope *all* of dock-hiding, `backgroundThrottling: false`, and `paintWhenInitiallyHidden: true` to `hiddenCapture(env)` (capture **and not** visible-override) rather than bare `isEvidenceCapture(env)`, so `MARVIN_EVIDENCE_VISIBLE=1` restores fully normal behavior including the Dock icon — matching the ticket's framing that the visible flag means "ask to see the window," not "see it but still hide the Dock."

No Decisions section is needed — the ticket specifies the exact mechanism (which calls to skip, which options to set, the override flag), leaving no open design choice for Gil to pick between.

## Tests first

All in `dashboard/test/capture_mode.test.js` (extending the existing file) unless noted.

1. **`isEvidenceVisible(env)`** (new, mirrors `isEvidenceCapture`'s existing test shape):
   - `'1'` → true; `' 1 '` (whitespace) → true.
   - `undefined`, `''`, `'0'`, `'true'`, `'yes'`, `'2'` → false; `{}` → false; `undefined` env → false (no throw).
2. **`hiddenCapture(env)`** (new):
   - capture=`'1'`, visible unset → `true`.
   - capture=`'1'`, visible=`'1'` (or `' 1 '`) → `false` (visible override wins).
   - capture=`'1'`, visible=`'0'`/`'yes'`/junk → `true` (only exact `'1'` counts as the override — same strict rule as capture itself).
   - capture unset/`'0'`, visible=`'1'` → `false` (visible flag is meaningless without capture; normal launch).
   - `env` is `undefined`, `null`, or a non-object (misuse) → `false`, does not throw.
   - extra/unrelated keys on `env` don't change the result (robust to malformed/huge env objects).
3. **Regression:** existing `installCaptureGuard` tests in the same file must keep passing unchanged — proves the crash-dialog guard (ticket's "no dialog" criterion) is untouched by this change.
4. **Wiring, by source-presence assertion** (new `describe` block, same technique as `screenshot_capture.test.js:87-97`, reading `electron/main/index.js` with `readFileSync` and matching regex — avoids booting real Electron inside vitest, consistent with how this repo already tests Electron wiring):
   - `index.js` imports `hiddenCapture` from `./capture_mode.js`.
   - the `ready-to-show` handler only calls `mainWindow.show()` guarded by `hiddenCapture(process.env)` (not unconditionally).
   - the `BrowserWindow` constructor options conditionally include `backgroundThrottling: false` and `paintWhenInitiallyHidden: true` keyed off `hiddenCapture(process.env)`.
   - `app.dock?.hide()` is called guarded by `hiddenCapture(process.env)`.
   - the `focusApp` passed into `createShowWindows(...)` is a no-op when `hiddenCapture(process.env)` is true, and still calls `app.focus({ steal: true })` otherwise.
5. **Misuse cases beyond the ticket's list**, covered by (1)-(2) above: malformed env (non-string values, missing env), repeats (calling `hiddenCapture` twice with the same env is pure/idempotent — implicit, no extra test needed), wrong platform (`app.dock` undefined on non-macOS — the `app.dock?.hide()` guard is covered by the regex/presence check using optional chaining; no separate behavioral test possible without a real non-mac Electron, which this repo doesn't do).
6. **Not unit-testable, done as a manual/live verification pass before closing the ticket** (this repo's own convention for this family of code — `capture_screenshot.mjs`/`box_feed_evidence.mjs` are themselves verified by running them for real, not inside `vitest`): build the app, spawn it once with `MARVIN_EVIDENCE_CAPTURE=1` and once with no env, and once with `MARVIN_EVIDENCE_CAPTURE=1 MARVIN_EVIDENCE_VISIBLE=1`, checking via `osascript` (`System Events` frontmost process name) before/after each spawn, a CDP screenshot's non-blankness (reusing `isBlankFrame`), and that a timer/animation value advances between two CDP reads ~1s apart (proving no throttling). Results get attached to the PR as evidence, per this repo's existing pattern for dashboard-ux tickets.

## Task List

1. In `dashboard/electron/main/capture_mode.js`: add `isEvidenceVisible(env)` and `hiddenCapture(env)`, following `isEvidenceCapture`'s exact trim-and-equal pattern.
2. Write/extend the pure-logic tests in `dashboard/test/capture_mode.test.js` for both new functions (tests 1-2 above) — must fail before step 1/3-6, pass after.
3. In `dashboard/electron/main/index.js`: import `hiddenCapture`; guard `app.dock?.hide()` next to the existing `installCaptureGuard(process)` call (~line 186).
4. In `createWindow()` (`index.js:392`): compute `const hidden = hiddenCapture(process.env)`; conditionally add `paintWhenInitiallyHidden: true` to the `BrowserWindow` options and `backgroundThrottling: false` to `webPreferences` when `hidden`; change the `ready-to-show` handler to call `mainWindow.show()` only `if (!hidden)`.
5. In the `createShowWindows(...)` wiring (`index.js:1324`): make `focusApp` a no-op when `hiddenCapture(process.env)` is true, else keep `() => app.focus({ steal: true })`.
6. Write the source-presence wiring tests (test 4 above) against the updated `index.js`.
7. Build the app and run the manual verification pass (test 6 above): hidden capture shows no window/no frontmost change, hidden screenshot is non-blank, timers aren't frozen, normal launch still shows, `MARVIN_EVIDENCE_VISIBLE=1` still shows. Attach results as PR evidence.
8. Run the full existing dashboard test suite (not just the new/changed files) to confirm nothing else regressed, per the full-suite-before-merge rule.