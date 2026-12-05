## North-star fit

**Reuses before adding anything new:**
- The existing `{"na": False, "error": "..."}` shape `capture_dev_evidence` already returns for a broken driver (`lib/evidence_capture.py:462-470`), already rendered by `mr_raiser._format_dev_evidence` (`lib/mr_raiser.py:162-163`) as a warning with no image line, and already covered by `test_the_pr_says_loudly_that_the_screenshot_failed`. A blank frame routes into that same shape — no new PR-formatting or merge-gate logic needed; "never pinned" is already a property of that branch today.
- `isEvidenceCapture` (`dashboard/electron/main/capture_mode.js`), already imported in `index.js:164` to silence the crash dialog in evidence mode, is the same flag that should silence the boot overlay.
- The injectable `run=subprocess.run` pattern already used by `capture_ios_simulator`/`capture_macos_app` (`lib/evidence_capture.py:330-344`) for testability, applied to `_default_capture_screenshot`.
- Pillow, already a pinned dependency (`requirements-ci.txt`, used in `lib/portfolio_motifs.py`, `lib/portfolio_apply.py` etc.) — no new image library.

**Simplest sufficient approach:** three narrow, independent fixes, not one general "quality layer":
1. One-line change to the `boot:data` IPC handler so evidence-mode launches never see the boot overlay (closes the actual root cause).
2. One pure pixel-uniformity check in Python, called from `capture_dev_evidence` right after a successful capture, reusing the existing `error` branch — no new except clause, no new PR shape.
3. `hover` plumbed only as far down as `_default_capture_screenshot`/`capture_screenshot.mjs`/`cdp_capture.js` — **not** added to `capture_dev_evidence`'s signature. Nothing calls it with a real point yet (no scrollbar config exists in this worktree), so forcing it through `capture_dev_evidence` would need an awkward conditional-forwarding lambda with no real caller to justify it. Any future caller (e.g. a project profile) gets it by passing `functools.partial(_default_capture_screenshot, hover=(x, y))` as `capture_screenshot=`, the same injection point that already exists.

**I inspected the previous failed attempt** (`refs/rescue/pipeline/g-eskayo/marvin#1488/...`, same ticket, sent back after 3 code-review iterations) to avoid repeating its mistakes. Concrete things I'm doing differently and why:
- It used `page.hover(selector)` (a CSS selector). The ticket says "hover **a point**" — I use explicit `{x, y}` viewport coordinates, the literal reading, and it sidesteps selector-matching against markup that doesn't exist yet.
- It never waited for the boot overlay to actually be gone before hovering/screenshotting — it only suppressed `show` at the IPC source, leaving the async IPC round-trip's `pending`-phase overlay (still opaque, still painted per `boot.css`'s unconditional `.boot-root` background) racing the screenshot. I close that with a best-effort `waitForFunction(() => !document.querySelector('.boot-root'))` before hovering/shooting.
- Its blank-frame test for the "accepts hover, still succeeds" path never wrote a real image file, so the assertion (`result["na"] is False`) passed whether or not blank-frame detection actually worked — a hollow test. I avoid this by always asserting the full success shape (`screenshot_path` + no `error` key) or the full failure shape, never a partial truth.
- It monkeypatched `ec._default_capture_screenshot` directly and, in one test, did `sys.modules.clear()`/restore — fragile, invasive global state mutation. I avoid needing that entirely by keeping `capture_dev_evidence`'s signature unchanged (point 3 above) and testing `_default_capture_screenshot` directly via its own injectable `run`.
- It indented a new function with 2 spaces inside a 4-space-indented file. I'll match the file's existing style.
- It changed `_head_sha`'s guard to skip the `gh api` call when `dev_evidence` has an `error` — this is a real (if minor) win: `_format_dev_evidence` never uses `head`/`ref` on the error branch, so fetching it is a wasted network round-trip. I'm keeping this fix (north star 1: don't spend a subprocess+network call on a value nothing reads).

**Resources:** no new dependencies, no new runtime cost beyond one pure pixel-stat pass over a fixed 1280×900 PNG (negligible, already-decoded in-process) and one short-lived, timeout-bounded DOM poll in the existing CDP session. Saves one wasted `gh api` call per failed-evidence PR.

**Phone-OS direction:** N/A — pipeline trustworthiness, not a user-facing surface.

**More capable or more passive:** more capable for the reviewer (Gil) — "Live screenshot captured from the running app" becomes a claim the pipeline can actually back up, so a green dev-evidence section can be trusted without him re-opening the PR to eyeball it, and a real capture failure now interrupts him instead of silently shipping an empty image.

## Decisions

None needed. Every open question here (the stddev threshold, scope limited to the dashboard's `capture_dev_evidence` path and not `capture_ios_simulator`/`capture_macos_app`, point-based vs. selector-based hover) is an ordinary engineering call I can justify from the code and the bug report, not a product preference with competing options Gil would want to weigh in on.

## Tests first

The ticket has no "How we'll try to break it" section, so these come from the three acceptance criteria plus the standard misuse list.

1. **Blank solid-color frame is refused** — `capture_dev_evidence` with a stub `capture_screenshot` that writes a uniform `(15,17,23)` PNG (the exact reported `#0f1117`) returns `{"na": False, "error": ...}` with no `screenshot_path`/`description`.
2. **Near-uniform scanline frame is refused** — stub writes a PNG matching the real CSS math: dark rows at `(15,17,23)` with every 3rd row lightened by white-at-2.7%-alpha blend (≈ `(21,23,29)`), reproducing the actual `.boot-raster` texture's statistics (computed stddev ≈ 3.3) — must still be refused.
3. **Real UI frame is accepted** — stub writes a high-variance synthetic image (random RGB per pixel) → success shape (`screenshot_path`, `description`, no `error`), asserted as the **full** dict, not a partial truth (the previous attempt's weak-test mistake).
4. **Corrupt/non-PNG file at the claimed path** — stub writes garbage bytes; must not raise, returns `{"na": False, "error": ...}`.
5. **Driver lies about success (missing file)** — stub returns a path but writes nothing; same non-raising error-dict requirement.
6. **Decompression-bomb-sized claim is refused, not crashed** — `is_near_uniform_frame` catches `PIL.Image.DecompressionBombError` alongside `OSError`/`ValueError` (documented, not a slow literal giant-file test — the image is always our own fixed-size capture, so this is defensive only).
7. **1×1-pixel degenerate image is refused** (trivially zero-variance; must not divide-by-zero or special-case away).
8. **Boot suppressed in evidence-capture mode** — new `bootResponse(env, gateFired)` in `boot_data.js`: evidence-capture env + gate `true` → `{show:false}`; no evidence-capture + gate `true` → `{show:true, data:...}`; gate `false` (reload) → `{show:false}` regardless of env.
9. **Boot-overlay wait doesn't hang or fail the capture** — `captureViaCdp` with a `page.waitForFunction` that rejects (overlay never clears) still proceeds to screenshot successfully (best-effort wait, swallowed timeout).
10. **Hover-before-shot** — `captureViaCdp` with `hover: {x, y}` calls `page.mouse.move(x, y)` before `page.screenshot`, verified by call order.
11. **No hover requested → no regression** — `page.mouse.move` never called when `hover` is omitted (mirrors the module's existing "never passes X" style of test).
12. **`_default_capture_screenshot` passes the hover point through** — fake `run` asserts the node-script argv includes `"x,y"` when `hover=(x,y)` is given, and omits the arg entirely when not (default stays a 3-element argv — explicit regression guard).
13. **`capture_screenshot.mjs` rejects a malformed hover arg loudly** — a non-`"\d+,\d+"` 3rd CLI arg exits non-zero with a clear usage message rather than silently hovering `NaN,NaN` (a person's mistake, invoked by hand or from a future misconfigured caller).
14. **`_head_sha` is never fetched for error/N/A dev evidence** — `_default_open_pr` with `dev_evidence={"na": False, "error": ...}` makes no `gh api` call (via `monkeypatch`, not manual module-attribute swapping).

Concurrency/repeats/permissions are not touched by this fix: no new shared or persistent state beyond the pre-existing per-process boot gate (already tested), and the pixel check is a pure, stateless, read-only function. Huge/malformed *external* input isn't a real attack surface — the image under test is always our own fixed-viewport screenshot, never externally supplied data, so I'm not building a general-purpose "attack this PNG" harness.

## Task List

1. **Fix the boot overlay in evidence mode (AC2).** Add `bootResponse(env, gateFired)` to `dashboard/electron/main/boot_data.js` (imports `isEvidenceCapture` from `./capture_mode.js`); wire `ipcMain.handle('boot:data', ...)` in `dashboard/electron/main/index.js:469` to call it instead of the inline ternary. Tests: item 8.
2. **Blank/near-uniform-frame detection (AC1).** Add `is_near_uniform_frame(image_path: Path, stddev_threshold: float = 6.0) -> bool` to `lib/evidence_capture.py` (`from PIL import Image, ImageStat`; grayscale-convert, compute `ImageStat.Stat(img.convert("L")).stddev[0]`; catch `OSError`, `ValueError`, `Image.DecompressionBombError` → `True`). Call it inside `capture_dev_evidence` right after `capture_screenshot(worktree_path)` succeeds; on a positive hit, return `{"na": False, "error": "..."}` instead of the success shape — no change to the existing `except` clause. Tests: items 1-7.
3. **Boot-overlay wait + hover-before-shot (AC2 robustness + AC3).** In `dashboard/src/lib/cdp_capture.js`: add a `BOOT_OVERLAY_SELECTOR = '.boot-root'` constant and a `bootWaitMs` option (default 4000); after `setViewportSize`, best-effort `await page.waitForFunction(...).catch(() => {})` for the overlay to clear; then, if a `hover: {x, y}` option is given, `await page.mouse.move(hover.x, hover.y)`; then screenshot. Tests: items 9-11.
4. **Plumb the hover point down to the CLI and the Python default capture (AC3).** `dashboard/scripts/capture_screenshot.mjs`: accept an optional 3rd CLI arg `"x,y"`, parse strictly, exit with a clear usage error on malformed input, pass as `hover` to `captureViaCdp`. `lib/evidence_capture.py`: give `_default_capture_screenshot` an optional `hover: tuple[int, int] | None = None` and an injectable `run=subprocess.run` (for both its `npm run build` and `capture_screenshot.mjs` calls), appending `f"{x},{y}"` to the node-script argv only when `hover` is given. `capture_dev_evidence`'s signature stays unchanged. Tests: items 12-13.
5. **Stop fetching an unused commit SHA on error/N/A evidence.** In `lib/mr_raiser.py:209`, extend the `head = ...` guard to also skip `_head_sha` when `dev_evidence.get("error")` is set (mirrors the existing `na` check; `_format_dev_evidence` never reads `ref` on that branch). Test: item 14.
6. Run the full dashboard (`npx vitest run`) and Python (`pytest lib/tests/test_evidence_capture.py lib/tests/test_mr_raiser.py` plus the targeted `dashboard/test/boot_data.test.js` and `dashboard/test/cdp_capture.test.js`) suites, then the full suites per the main-green/full-suites-before-hand-merge convention, before considering this done.