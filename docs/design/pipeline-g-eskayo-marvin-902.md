## North-star fit

**Reuses before adding anything new:**
- The file-watch → pure bridge-function → `evaluateJavaScript`/`eval` → `window.__map` push pattern already built for `work.json` (`brain-map/DesktopLive/Activity.swift:34-43` `workCall`, mirrored in `brain-map/desktop-live-linux/host.js:67-72`, wired in `main.swift:369-395`'s `checkForWork`/`checkForUpdate`). Stage View gets a new `stage-view.json` → `stageViewCall` → `window.__map.setStageView(bool)` leg of the exact same machinery, each side unit-tested the same way `workCall` already is (`ActivityTests.swift`, `host.test.js`).
- `template.html`'s existing runtime-flag + test-hook pattern: the `SNAPSHOT` flag with its `window.__map.snapshot()` getter (line 1948) and the `window.__map.driveExternally()`/`renderFrame` harness `tests/labels.test.mjs` already drives headlessly via Playwright. `STAGE_VIEW`/`setStageView()`/`stageView()` slot in next to it, so the existing test harness and CI story cover it for free.
- `export_snapshot.py`'s `scan_for_leaks` regex set (home paths, IPs, emails, tokens) — reused as the detector in the adversarial DOM-scan test, not as the redaction mechanism itself: that script bakes a filtered page at build time for the public website snapshot, which is the wrong shape for a live, instantly-toggleable switch. Stage View has to redact at render time so new live events stay hidden without a rebuild.
- `dashboard/src/lib/tabs.js`'s feature-flag-driven visibility pattern, as the template for a small `stage_view.js` lib + toggle on the dashboard side.

**Simplest sufficient approach:** redact only at the points text actually reaches the screen (canvas `fillText`, tooltip `textContent`, tray/`#sel-name`/`#code-name`), gated by one runtime flag, inside the one shared `template.html` page. No change to `generate.py` or `work_view.py` — the page already receives full live data; hiding it is a render-time concern. This also means a future dashboard "map tab" (not yet built — see below) inherits Stage View for free the moment it loads the same page, which is the compounding-leverage case for doing it here rather than per-surface.

**Where it saves/spends:** zero added model/token cost (pure client-side JS/Swift/Python-free logic, trigger-based like its siblings, never polled on a timer beyond the existing mtime checks). It spends a small, bounded amount of new code across three runtimes (browser JS, Swift, Linux-host JS) because that's how many processes already touch this page.

**More capable, not more passive:** this is a guardrail that lets Gil demo and screen-share without hand-sanitizing data beforehand — it removes a risk, not a decision he'd otherwise make himself.

**Machine:** no placement implication (dashboard/UI code, not a compute job).

**Scope reality check (found while reading, not guessed):** the "map" has three defined surfaces (CONTEXT.md glossary) — wallpaper, a dashboard map tab, and the website snapshot. Only the **wallpaper** (`template.html` via `DesktopLive`/`desktop-live-linux`) exists today; there is no map tab in `dashboard/src/lib/tabs.js` yet. The snapshot is already "public data only" via `export_snapshot.py` and carries no live ticket/people data, so it's out of scope. Likewise, **Vitals itself isn't built**: `rg -i vitals dashboard/src dashboard/electron` turns up only `LoopsPanel.jsx`/`loops_view.js` and `AccountsPanel.jsx` — the tab that's supposed to absorb Health+Metrics+Loops per CONTEXT.md's re-homing table ships in ticket #878, not yet. And **"demo hold" doesn't exist as code anywhere** — it's a bullet in the W0 fix list under ticket #392 (still open, scoped only to a rebuild lock) and #443 (closed, scoped only to "rebuild within minutes"); no switch, flag, or file implements it. These three gaps are real design decisions, not implementation nits — they're in the Decisions section below rather than guessed.

## Tests to write first

One per "How we'll try to break it" bullet, plus adjacent misuse the ticket didn't spell out:

1. **DOM/leak scan** (`brain-map/tests/stage_view.test.mjs`, new, using the same Playwright `driveExternally`/`renderFrame` harness as `labels.test.mjs`): load the page with a fixture tree containing real-looking ticket titles, file paths, a private project name and a person's name; turn Stage View on; serialize `document.body.innerHTML`; run it through `export_snapshot.py`'s `scan_for_leaks` patterns *and* a direct string-match against every private fixture value. Assert zero hits. Assert `window.__map.nodes()` (shape/color/position/count) is byte-identical to Stage-View-off, proving "structure, colour, shape and motion unchanged."
2. **Tooltips and hover labels** (same file): simulate hover over a node with Stage View on; assert `#tooltip .name`/`.plain`/`.desc` are empty while `#tooltip` still displays (hover interaction itself isn't broken).
3. **A new event arriving while Stage View is on** (same file): with Stage View already on, call each of the three live-update channels in turn — `window.updateTreeData(...)`, `window.applyWork(...)`, `window.triggerActivity(...)`/`window.demoAddNode(...)` — each carrying a fresh, never-before-seen private-looking name; drive frames; assert the newly drawn label/tooltip for that node is still blank. (Three sub-cases, since each channel is a separate code path that could independently leak.)
4. **Off restores everything** (same file): toggle Stage View off after on; assert every label/tooltip/tray/`#sel-name`/`#code-name` text returns to exactly what it showed before — guards the "a person forgets it's stuck on" and "stale state" failure modes by proving off is a true round-trip, not a one-way redaction.
5. **Bridge parsing — macOS** (`brain-map/DesktopLive/tests/ActivityTests.swift`, extend): new `stageViewCall(text:)` mirroring `workCall`'s existing tests — malformed JSON → nil (no push, no crash); `{"on":true}`/`{"on":false}` → the exact right `evaluateJavaScript` string.
6. **Bridge parsing — Linux** (`brain-map/desktop-live-linux/host.test.js`, extend): the equivalent `stageViewCall` pure-function tests, same malformed/valid cases.
7. **Reload / new screen picks up current state** (extend `main.swift`'s existing "and again after a page load" pattern used for `work.json`, plus an `ActivityTests.swift` case): a freshly loaded page or newly attached `webView` gets the *current* `stage-view.json` state immediately, not just on the next change — covers stale state on reload/multi-monitor.
8. **Rapid/concurrent toggling**: on→off→on within one poll interval converges on the correct final state, never flickers — covers repeats/wrong-order/concurrency.
9. **Malformed/huge/missing `stage-view.json`**: corrupt JSON, truncated mid-write, or a garbage-filled huge file is ignored like `workCall` already ignores a bad `work.json` — keeps last-known-good state, never crashes the host or blanks the page. Covers bad/empty/huge/malformed input and "a dependency failing."
10. **Unwritable state file**: the dashboard's writer surfaces a clear error instead of silently reporting Stage View as "on" when the write failed (ties to the "honest status, never false green" rule) — `dashboard/test/stage_view.test.js`, new.
11. **Vitals-surface redaction** (`dashboard/test/<component>.test.js`, exact target(s) depend on the `vitals-scope` decision below): with Stage View on, rendered rows never include the raw ticket title/file path/person-name fields a fixture provides, while status/severity/category text is untouched.
12. **Demo hold composes as OR** (depends on `demo-hold-scope` decision below): manual switch and demo-hold flag combine so either one being true turns Stage View on; turning demo hold off while the manual switch was never touched returns to off (no stuck state).

## Decisions

<!-- marvin:decisions -->
### demo-hold-scope: "It turns on with the demo hold" needs a demo-hold switch, and none exists in code yet (W0's #392/#443 only cover the rebuild lock and rebuild timing). How much of it should #902 build?
- [ ] Build a minimal standalone `demoHold` flag now (persisted the same way as Stage View), wire Stage View to it as OR, and leave the rebuild-pause behaviour from W0 for its own later ticket
- [ ] Build the full W0 demo-hold switch here (pauses rebuilds *and* forces Stage View)
- [ ] Ship Stage View with only its manual switch for now; drop "turns on with the demo hold" from this PR and file it as a follow-up once a demo-hold ticket exists

### vitals-scope: Vitals itself isn't built (#878 pending) — today's stand-ins are the Health tab, Metrics tab, and the Loops panel. Which should carry Stage View redaction now?
- [ ] All three (Health, Metrics, Loops panel) — most coverage, most code touched, but two tabs that are slated for deletion
- [ ] Only the Loops panel / "needs you" list — the piece closest to Vitals' eventual "what needs you" column
- [ ] Defer the Vitals half of this ticket until #878 ships the real tab; land only the map/wallpaper half now

### switch-placement: Where does the manual Stage view switch live? There's no Vitals or Map tab yet, and it must also affect the wallpaper, which isn't inside any tab.
- [ ] A small always-visible control in the dashboard's global header, independent of which tab is open
- [ ] Inside whichever surface wins `vitals-scope` (e.g. a button on the Loops panel or Health tab)
- [ ] Both: a header shortcut plus a fuller control inside Vitals once it exists

## Task List

1. Add `STAGE_VIEW` runtime flag to `brain-map/template.html`: default off, settable via `?stage=1` for manual testing, with `window.__map.setStageView(bool)` / `stageView()` alongside the existing `snapshot()` getter.
2. Introduce one `displayName(node)` helper in `template.html` and route every text-producing site through it: the canvas label in `drawLabels()` (~line 1909), the tooltip's `.name`/`.plain`/`.desc` population (~lines 1375-1403), the tray item label (~lines 685, 1253, 1261), `#sel-name` (~line 1424), and `#code-name` (~line 1462). When `STAGE_VIEW` is on, it returns empty text; category/legend labels (`CAT[k].label`, `#legend`) are left alone since they're structural, not data-derived.
3. Write `brain-map/tests/stage_view.test.mjs` (tasks 1-4 from the test list above) against this change before wiring any cross-process bridge, using the existing `driveExternally`/`renderFrame` Playwright harness.
4. Add `stageViewCall(text:)` to `brain-map/DesktopLive/Activity.swift` (mirroring `workCall`) and its test in `ActivityTests.swift`.
5. Add the equivalent `stageViewCall` to `brain-map/desktop-live-linux/host.js` (mirroring `workCall`) and its test in `host.test.js`.
6. Wire both into their hosts: `main.swift` gets a `checkForStageView()` beside `checkForWork()`, reading `~/.agents/brain-map/stage-view.json`; the Linux host's poll loop gets the equivalent call. Both re-push current state on page load/new screen (test 7).
7. Build the shared state file's writer/reader: a small `brain-map/scripts/stage_view.py` or `dashboard/electron/main/stage_view.js` (whichever side owns the write, per `switch-placement`) that reads/writes `stage-view.json` and is the one source of truth. Cover malformed/huge/missing file and unwritable-file cases (tests 9-10) here.
8. Mock up the Stage view switch's look and placement for Gil's sign-off, per the ticket's own "needs Gil's sign-off" line and the `switch-placement` decision — no code ships the visible control until that's approved (ADR precedent: #773, #279).
9. Once approved, build the dashboard-side toggle (`dashboard/src/lib/stage_view.js` + a small component) wired to the shared state file/IPC, and the redaction pass on whichever component(s) `vitals-scope` selects (test 11).
10. Wire `demoHold` per the `demo-hold-scope` decision, composing with the manual switch as OR (test 12).
11. Full round-trip and concurrency pass (tests 4, 8) across all three processes (browser page, DesktopLive, Linux host) before closing out.