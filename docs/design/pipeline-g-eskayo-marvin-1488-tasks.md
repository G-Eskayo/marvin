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