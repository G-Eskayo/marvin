## North-star fit

**Reuses:** the exact boot-skip pattern already proven in `dashboard/scripts/merge_motion_evidence.mjs:75-80` and `mr_by_project_evidence.mjs:73` (`page.locator('.boot-root').count()` + `page.keyboard.press('Escape')`, debounced, bounded tries) — this is the *documented, intentional* escape hatch BootSequence.jsx already ships ("Any click or key skips it"). It has never been wired into `cdp_capture.js`'s `captureViaCdp`, which is the one path every other UI ticket's default evidence goes through (`capture_screenshot.mjs` → `evidence_capture.py:_default_capture_screenshot`). Seven one-off evidence scripts independently re-invented a cruder version (`sleep(6000)` + one `Escape`); porting the mature version into the shared function removes the need for any future script to reinvent it again. Also reuses the existing error-propagation contract untouched: `capture_screenshot.mjs` already does `console.error(...); process.exit(1)` on `!result.ok`, which `evidence_capture.py`'s `except subprocess.CalledProcessError` already turns into `{"na": False, "error": "capture failed: ..."}`, which `mr_raiser.py:_format_dev_evidence` (line 167-168) already renders as "⚠ Screenshot missing" in the PR body. So the refusal path needs **zero Python changes** — only the three JS files that do the actual capture.

**Why simplest sufficient:** no new npm dependency for PNG decoding — the blank-frame pixel check runs inside the already-attached Chromium page via `createImageBitmap`/`OffscreenCanvas` (browser decodes its own screenshot), returning only a small quantized sample to Node. No main-process/IPC changes (`electron/main/index.js`'s `boot:data` handler, `capture_mode.js`) — the capture side fixes itself without touching how the app boots for real users, keeping blast radius inside the evidence-capture module the ticket actually names as broken.

**Where it spends/saves:** adds up to ~1.5-24s per UI-touching capture (bounded, same budget the existing merge-motion script already pays) only while the boot overlay is actually up; zero added cost once it's gone, and a boot that was never going to show costs the same single debounce window as today's established pattern. No added dependency weight.

**More capable, not more passive:** reviewers now see what they're approving, or an explicit, honest refusal instead of a silently wrong screenshot — directly serving "what a PR shows is what the change looks like."

**Scope boundary (not a Decision):** AC3 ("the capture can hover a point before the shot") is implemented as a capability in `captureViaCdp`/`capture_screenshot.mjs` (selector-based, via Playwright's own `page.hover()` — no new coordinate math). I'm **not** wiring a per-ticket hover config through `project_profile.py`/`run_ticket.py`/`mr_raiser.py`, since no AC asks for that and `capture_dev_evidence` currently takes no per-ticket UI config at all for the dashboard path (unlike the iOS/macOS scene configs). That's a follow-up if a future ticket (e.g. the scrollbar one) needs it wired end-to-end.

## Tests first

No "How we'll try to break it" section exists on this ticket, so the adversarial list below is derived from the general mandate.

**`isBlankFrame` (pure, `dashboard/src/lib/screenshot_capture.js`) — no browser needed:**
1. All-identical-color sample → blank.
2. Identical color + subtle per-pixel noise matching the reported bug (flat `#0f1117` + faint scanline texture) → still blank.
3. Varied real-UI-like sample (many distinct quantized colors: panel bg, chip colors, text) → not blank.
4. Sparse-but-real UI near the threshold (e.g. white bg + a border + one button color) → not blank (false-positive guard).
5. Empty/zero-length array → does not throw; fails closed (treated as blank).
6. Malformed input (length not a multiple of 4, `NaN`/`undefined` entries, wrong type) → does not throw; fails closed.
7. Single-pixel sample → doesn't crash; blank (only one color possible).
8. Varying alpha, fixed RGB → doesn't crash; classified on RGB.

**`captureViaCdp` (`dashboard/src/lib/cdp_capture.js`, mocked `page`/`chromium`/`spawn` — existing DI pattern in `cdp_capture.test.js`):**
9. Boot overlay present, clears after several `Escape` presses within the bound → screenshot taken only after it clears; `Escape` sent once per "present" poll.
10. Boot overlay never clears within max tries → loop terminates in bounded time (no hang), capture proceeds anyway and gets caught by the blank-frame check (layered defense, not a silent pin).
11. `<main>` never mounts within its wait window (renderer never finishes loading) → clear `ok:false` error, not a hang.
12. The pixel-sampling `page.evaluate` call itself throws (CDP hiccup) → clear `ok:false` error, no file written, process still cleaned up.
13. `hoverSelector` given but element doesn't exist (stale selector) → clear `ok:false` error via the existing catch-all, not a hang.
14. `hoverSelector` given and exists → `page.hover(selector)` called before `page.screenshot`.
15. No `hoverSelector` (back-compat, existing callers) → behavior unchanged from today.
16. Non-blank sample → `writeFile` called exactly once with the buffer and `outputPath`; returns `{ok:true, path}`.
17. Blank sample → `writeFile` is **never** called (AC1: "never pinned"); returns `{ok:false, error: /blank frame/}`.
18. Existing regression tests in `cdp_capture.test.js` (attach failures, Electron exiting, no content window, failing screenshot, spawn throwing) continue to pass against the new buffer-then-write flow.
19. `freePort` concurrency test already covers port collision; nothing in this change touches shared state, so no new concurrency test needed there.

**`capture_screenshot.mjs` CLI (source-pattern test, matching `screenshot_capture.test.js`'s existing convention of grepping the script's source):**
20. Hover arg, when passed on the CLI, is forwarded into `captureViaCdp({ hoverSelector })`.
21. Hover arg omitted → script still runs with the existing two-arg usage, unchanged.

## Decisions

None needed — the blank-frame thresholds (grid size, quantization step, minimum distinct colors) are tunable implementation constants I'll land with defaults chosen to catch the reported bug and pass the false-positive guard test (#4), not a product choice for the owner.

## Task List

1. Add `isBlankFrame(rgba, opts)` to `dashboard/src/lib/screenshot_capture.js`: quantizes sampled RGBA pixels and flags "blank" when the number of distinct quantized colors is below a small threshold; fails closed on empty/malformed input. Write its unit tests first (list above, #1-8).
2. In `dashboard/src/lib/cdp_capture.js`, after `page.waitForLoadState('domcontentloaded')`:
   - wait for `page.locator('main')` to mount (bounded timeout, clear error on failure),
   - port the boot-skip loop from `merge_motion_evidence.mjs` (`.boot-root` count + `Escape`, debounced, bounded tries) as an injectable, testable step,
   - if `hoverSelector` is passed, `await page.hover(hoverSelector)` before screenshotting,
   - take the screenshot as a buffer (no `path`), sample it down via `page.evaluate` (`createImageBitmap`/`OffscreenCanvas`, no new npm dependency), call `isBlankFrame`,
   - on blank: return `{ok:false, error: 'blank frame: ...'}` without writing anything,
   - on success: write the buffer via an injectable `writeFile` (default `fs.writeFileSync`) and return `{ok:true, path}`.
3. Update `dashboard/test/cdp_capture.test.js`: extend the fake `page`/mocks to cover `locator('main').waitFor`, `locator('.boot-root').count`, `keyboard.press`, `evaluate` (pixel sampling), `hover`, and a buffer-returning `screenshot`; update existing assertions from "path passed to `page.screenshot`" to "buffer passed to `writeFile`"; add the new cases (#9-17).
4. Update `dashboard/scripts/capture_screenshot.mjs` to accept an optional third CLI arg (hover selector) and forward it as `hoverSelector` to `captureViaCdp`. Add the source-pattern tests (#20-21) to `dashboard/test/screenshot_capture.test.js`.
5. Run the dashboard's full vitest suite (not just the touched files) before considering this done, per the repo's "full suites before a hand-merge" rule.
6. In the plan/PR, note the hover-config-wiring scope boundary (item 3 under North-star fit) explicitly so it isn't mistaken for a missed AC.