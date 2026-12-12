## North-star fit

**Reuses:** the work already exists — commit `b1e34e3c` on `origin/ticket/dashboard-scrollbar` (`dashboard/src/index.css` + `dashboard/test/scrollbar_style.test.js`), built and reviewed by Gil on 2026-12-02 (option D from his side-by-side preview). I diffed its hunk against current `main`'s `dashboard/src/index.css` (same surrounding lines — `.titlebar` block immediately before the merge-motion CSS) and it applies cleanly; nothing has touched that region since. The task here is "rebase it on main, run the suite, attach a hover screenshot, open the PR" (triage note, 2026-12-03) — not a rebuild. For the screenshot I reuse `dashboard/scripts/capture_screenshot.mjs`'s existing `[hover-selector]` arg and `dashboard/src/lib/cdp_capture.js`'s `hoverSelector` plumbing (already shipped by ticket #1488, `captureViaCdp:76`) with `main` as the selector — the same scrollable-root selector `skipBootSequence` (`cdp_capture.js:25`) and `scroll_memory_evidence.mjs` already treat as the app's one scrolling container (`App.jsx:174`, `overflow-auto`).

**Why simplest sufficient:** two files, zero new code beyond one defensive test (below). No wiring of hover-selector support into `evidence_capture.py`/`project_profile.py`/`mr_raiser.py` — #1488's design doc explicitly called that out as a deferred follow-up "if a future ticket... needs it wired end-to-end," and nothing in #1487's AC asks for it; a one-off manual `node capture_screenshot.mjs <path> main` call is enough to produce the evidence this PR needs.

**Where it spends/saves:** near-zero — cherry-pick + one test + one build + one screenshot capture (~10-20s, same budget `merge_motion_evidence.mjs` already pays). No new dependency, no new abstraction.

**Colour check:** `#f0b32a` (drag state) is the exact literal from `config/palette/wezterm.json`'s "main text (amber)" pair — reused, not invented. `#b8871f` (hover state) is new (not used anywhere else in the repo), but the existing test computes WCAG contrast at runtime against the two real backgrounds actually used in the app (`#0f1117` — `--dash` in `boot.css:3`, the window background; `#0a0a0a` — `.mm-chip`'s panel background in `index.css:30`) and asserts ≥3:1 for both hover and drag colors on both. That's not stale — I confirmed those two hex values are still live in the current codebase.

**More capable, not more passive:** purely cosmetic consistency fix (matches the terminal's own style); doesn't change what the user does, just removes a visual mismatch Gil flagged.

## Decisions

None. Gil already picked option D and the exact colors on 2026-12-02; nothing here is still open.

## Tests first

The ticket has no "How we'll try to break it" section, so per the general mandate, here's what a CSS-only change can actually be attacked by. The existing pinned test (`dashboard/test/scrollbar_style.test.js`) already covers:
1. Thumb and track are `transparent` at rest (nothing shows).
2. Thumb is square (`border-radius: 0`).
3. Hover color and drag color each clear ≥3:1 against both real backgrounds (`#0f1117`, `#0a0a0a`).
4. Drag color is pinned to the exact approved hex (`#f0b32a`).
5. A missing/renamed rule fails loudly (`rule()` returns `null`, `.match()`/`.toMatch()` throws) rather than silently passing — matches "verify fails when code changes without a test changing."

One gap I'll close before touching anything else: nothing currently locks that the **track and corner stay transparent under `:hover`/`:active` too** — today that's true only because no competing rule exists; a later edit adding `*:hover::-webkit-scrollbar-track { background: ... }` would violate "no bar at rest... only the thumb" and nothing would catch it. New test, same file:
6. `*:hover::-webkit-scrollbar-track` and `*:hover::-webkit-scrollbar-corner` (and their `:active` forms) are absent from the stylesheet — only the thumb rules exist for hover/drag.

Everything else in the general mandate doesn't apply to a static two-rule CSS change with no runtime dependency, no I/O, no concurrency, and no permissions surface (bad/huge/malformed input, dependency failure, repeats/concurrency, wrong permissions, stale state — none are reachable here).

## Task List

1. Cherry-pick `b1e34e3c` (`dashboard/src/index.css`, `dashboard/test/scrollbar_style.test.js`) from `origin/ticket/dashboard-scrollbar` onto this branch (`pipeline/g-eskayo/marvin#1487`, currently clean at `main`@`79cab2d6`). Confirm no conflicts (verified clean by context-line comparison above) and that the result has exactly one scrollbar block, not a duplicate.
2. Add test #6 above to `dashboard/test/scrollbar_style.test.js` (track/corner never styled under `:hover`/`:active`).
3. Run `npm test` in `dashboard/` (full vitest suite, not just the new file) — confirm everything passes.
4. `npm run build` in `dashboard/`, then `node scripts/capture_screenshot.mjs <path> main` to capture a hover-state screenshot of the real built app (selector `main`, the app's one scrollable root).
5. `marvin-show` the screenshot.
6. Push the branch and open the PR with `Closes #1487`, following the existing dev-evidence PR body schema, with the screenshot attached/linked.
7. Note (not a task in this repo): the issue comment flags `instance/docs/plans/terminal-style-redo-2026-12-02.md:65` as prematurely marked "Done." That path doesn't exist anywhere in this (`G-Eskayo/marvin`) checkout — it's in a separate "instance" repo per the engine/instance split (ADR 0071) — so it's out of scope for this worktree/PR. Once this PR merges, that status line becomes true; reconciling the doc itself needs a session in that other repo.