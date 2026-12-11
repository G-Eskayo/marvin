## North-star fit

**Reuses, before adding anything:**
- The established "mock-up first" pattern itself: `docs/design/<ticket>-<name>/index.html` (+ scripts/CSS beside it, a `shoot.mjs`, a `README.md`), opened inside MARVIN via the existing "Try the mock-up" button (`MockupLauncher.jsx` → `mockup_window.js`/`mockups.js`, #938), exactly as `docs/design/864-projects-shipped/` and `docs/design/847-health-card/` already do. No new viewing mechanism is needed.
- `show_window.css`'s celestial-navigation tokens (`--bg`, `--amber`, `--green`, `--line`, `--dim`, the HUD hairline/diamond-node motif) for every new chrome/tab visual, instead of inventing a new palette.
- The pure-logic-module-plus-test pattern from `docs/design/864-projects-shipped/projects_shipped.js` + `dashboard/test/projects_shipped_proto.test.js`: tab open/close/focus/overflow behaviour is extracted into one DOM-free module so the "how we'll try to break it" list can be tested even though this PR ships no real feature.
- `docs/design/864-projects-shipped/shoot.mjs`'s screenshot convention (1440 / 860 / narrow-Mini width, sideways-scroll warning, hash-param scenes) for the new mock-up's screenshots.
- `docs/agents/decisions-format.md` for the Decisions block the ticket requires.
- The real `show_window.js` already has the per-project window, the history strip, and `pickShowBounds` (opens on the Mac in use, remembers size/place) — **nothing here touches that file**; the mock-up only has to look consistent with it, not integrate with it.

**Why this is the simplest sufficient approach:** the ticket is explicit — *"The first PR is mock-ups only... Nothing is built until Gil has chosen."* Building real tab/chrome code into `show_window.js`/`ShowWindow.jsx` now would be unapproved UI work (`feedback-no-unapproved-ui-changes.md`, `feedback-confirm-ui-interaction-first.md`) and would contradict the ticket's own build order. A static, clickable HTML page with scene/hash params, reviewed the same way #864 and #847 were, is the smallest slice that lets Gil actually choose.

**Where it spends/saves:** zero runtime tokens (static HTML/JS, no Electron/main-process change); the only ongoing cost is the one-time build of the mock-up and a small pure-JS test file. Matches the ticket's own "Spends no tokens."

**Open design dependencies, not re-litigated here:** #1070 (glass fade) and #1071 (WezTerm tab drawing) are both still open/undecided. The mock-up approximates #1070's stated target (30% unfocused / 60% focused) as a static look, and keeps the file-tab visual generic (label + kind tag + close control, no chat-state glyphs) rather than pre-empting #1071's chat-tab design — those two tickets keep ownership of their own decisions.

**More capable, not more passive:** this gives Gil side-by-side, clickable options to choose from (not a text description), so he picks with his eyes instead of imagining it from prose — directly serves north star 3 ("Gil sees all he was shown, together").

## Decisions
<!-- marvin:decisions -->
### chrome: Which frameless window-chrome style?
- [ ] A: Fully redrawn — no native traffic lights; close/minimise/full-screen are flat MARVIN-palette controls drawn in the header itself
- [ ] B: Native traffic lights inset into a MARVIN-styled header band (`titleBarStyle: 'hiddenInset'`), kept at their native position and behaviour but sitting on MARVIN's colours instead of grey

### overflow: How do 20+ open tabs stay reachable?
- [ ] A: Horizontal scroll on the tab strip, with fade-in arrow buttons at either edge once it overflows
- [ ] B: Tabs shrink to a minimum width and keep truncating as more open; never scrolls
- [ ] C: Tabs past a width cap collapse into a "+N more" menu

### close-affordance: How does a tab show its close control?
- [ ] A: An × only on hover/focus (quieter bar)
- [ ] B: An × always visible on every tab

(Cmd+W / keyboard close works in every option regardless of the answer here — not itself a question.)

## Tests to write first

All in one new pure module, `docs/design/1162-show-tabs/show_tabs.js` (no DOM, mirrors `projects_shipped.js`), covered by `dashboard/test/show_tabs_proto.test.js` (mirrors `projects_shipped_proto.test.js`) — written and red *before* `index.html` exists:

1. **Twenty items shown in a row** — `openTab` 20 times keeps all 20 reachable (none silently dropped); `visibleTabs(tabs, width)` returns a correct visible/overflow split at a narrow width.
2. **The same file shown twice** — second `openTab` with the same identity (same resolved path / PR target+path / URL) focuses the existing tab; tab count stays unchanged, no duplicate.
3. **A file deleted while its tab is open** — reusing an existing identity whose last known state is `error` still focuses that tab (doesn't fork a second one); the tab itself is never force-closed by a content error.
4. **Two "chats" showing into one window at once** — two `openTab` calls racing (same project, different identities) both land as distinct tabs in call order, regardless of which resolves first; no tab is overwritten.
5. **A tab closed while it's loading** — `closeTab` on a tab whose item is still `pending` removes it cleanly and returns a sane next-active tab; a late-arriving resolution for that same closed identity after `closeTab` must not resurrect the tab (stale-state case).
6. **A very long file name** — `openTab` with a 300-char label never throws and the tab's stored label is suitable for CSS truncation (layout/overflow math isn't driven by raw label length).
7. **Keyboard-only use** — `moveFocus(tabs, activeId, dir)` moves focus left/right without wrapping past either end (or wraps, per chosen behaviour — pick one and test it); `closeTab` of the active tab lands focus on a defined neighbour (previous tab), never `null`/undefined when other tabs remain.
8. **Dashboard restarted with tabs open** — `show_tabs.js` has no persistence call of its own; a fresh module/state has zero open tabs and an untouched history list — asserts no new store was added (matches the "adds no new store" north-star claim).
9. **Misuse the list didn't name:**
   - empty/malformed input: `openTab(tabs, null)` / `openTab(tabs, {})` is a no-op or throws a typed rejection, never silently creates a blank tab.
   - `closeTab`/`focusTab` with an id that doesn't exist: no-op, returns the input unchanged, never throws.
   - `moveFocus` on an empty tab list: no-op.
   - re-focusing the already-active tab: no-op (no reorder, no event).
10. **A window moved to a screen that's since been unplugged** — out of scope for `show_tabs.js` (owned by the existing, already-tested `show_bounds.js:pickShowBounds`); note in the mock-up README that the frameless chrome's custom controls must still hit-test correctly under `pickShowBounds`'s fallback-to-centred behaviour, verified visually via a dedicated screenshot scene rather than a new unit test (no new code path to unit-test).

## Task List

1. Write `dashboard/test/show_tabs_proto.test.js` first, covering tests 1–9 above against a not-yet-existing `show_tabs.js` (red).
2. Write `docs/design/1162-show-tabs/show_tabs.js`: pure functions `openTab`, `closeTab`, `focusTab`, `moveFocus`, `visibleTabs` — no DOM, no Electron — until the test file is green.
3. Build `docs/design/1162-show-tabs/index.html` (+ a small render script, reusing `show_window.css` tokens) that wires `show_tabs.js` to a static DOM, with hash-param scenes for: normal (3 tabs), twenty-tabs-overflow, duplicate-reshow, deleted-file-tab, tab-closed-while-loading, long-filename, keyboard-focus-ring — plus `chrome=a|b` and `close=hover|always` and `overflow=scroll|shrink|menu` toggles so every Decision option is independently viewable.
4. Add `docs/design/1162-show-tabs/shoot.mjs`, modelled on `docs/design/864-projects-shipped/shoot.mjs`: screenshots at 1440px, 860px, and <900px (Mini-narrow, per `feedback-gil-views-mockups-narrow-on-mini.md`) for every scene × each Decision option, with the existing sideways-scroll warning kept.
5. Write `docs/design/1162-show-tabs/README.md`: status line ("mock-up for approval; `dashboard/electron` and `dashboard/src` are unchanged"), how to open it (Chrome-from-Finder with `?scene=`/`#chrome=` params, and "Try the mock-up" once the PR exists), the scene list, and "How it's made" crediting `show_window.css`, `show_window.js`'s existing per-project/identity model, and `projects_shipped.js`/`shoot.mjs` as the templates reused.
6. Run the screenshots, pick one representative shot per Decision option, and open the PR: title names #1162, body is "Part of #1162" (not "Closes" — the real build isn't this PR), screenshots placed above the `## Decisions` block (one row of images per question, per `docs/agents/decisions-format.md`), followed by the three-question Decisions block above.
7. Run the dashboard JS test suite locally before marking ready (`show_tabs_proto.test.js` plus the existing suite, to confirm nothing elsewhere regressed) — no Python tests apply since nothing outside `docs/design/` and `dashboard/test/` changes.