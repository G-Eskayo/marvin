## North-star fit

**Reuses:** `brain-map/export_snapshot.py:111-129` (`lock_private_projects` — the `visibility != "PUBLIC"` predicate that already decides which project nodes lose their name/desc/plain/path) and `brain-map/export_snapshot.py:132-169` (`anonymize_machines` — the exact "keep `cat`/colour/shape, replace identifying text with `kind` + dedupe count" idiom this ticket needs for tickets/workers). Also reuses the page's existing live-toggle convention (`var WALLPAPER = /[?&]wallpaper=1\b/.test(location.search)` etc., `template.html:269-283`), its already-exposed test seam `window.__map` (`brain-map/tests/work.test.mjs:47-183`), and the Swift→page push bridge in `brain-map/DesktopLive/Activity.swift` (`workCall`/`activityCall`, re-serialised JSON so nothing can "break out of the call" — the same discipline applies to a new `stageCall`). No new redaction concept is invented; this generalises one that already ships for the portfolio snapshot into a live, toggleable form.

**Why this is the simplest sufficient approach:** redact once, at the few functions in `template.html` that turn incoming tree/work/activity data into drawn text (tooltip, tray label, edge "touched <file>" label), gated by one mutable flag (`STAGE`). Every consumer of that page — the macOS wallpaper, the Linux wallpaper, a future dashboard embed, a browser tab — inherits the fix for free, because none of them have their own rendering logic; they all load the same `template.html`. Redacting separately in `work_view.py`, `generate.py`, *and* the page would be three places to keep in sync for one rule.

**Where it spends/saves:** one new small cross-process flag file (~1 KB), no new polling (DesktopLive already watches files and pushes via `evaluateJavaScript`; one more watched file costs nothing new). No model/token cost — this is pure UI logic.

**Phone-OS direction:** neutral — a demo-privacy feature, not an OS-shaping decision either way.

**More capable or more passive:** more capable — it's what lets Gil show MARVIN to someone (a recruiter, the Dec 7 investor demo) without manually dodging the camera or editing data first.

---

## Scope found during research (read this before the task list)

- **Neither "the map" nor "Vitals" exist as dashboard views yet.** `dashboard/src/lib/tabs.js` lists `metrics, workshop, mr-review, health, docs, activity, portfolio` — no `vitals`, no `map`. #878 ("Vitals replaces Metrics and Health") and #873 ("Vitals tab mock-up... with the live map") are both still **open**. "The map" that already exists and *is* shown to people today is `brain-map/template.html`, served as the desktop wallpaper (`brain-map/DesktopLive/main.swift`, loaded with `?wallpaper=1` baked in at launch) and exported statically for the portfolio (`export_snapshot.py`). That page is the real target for AC1/AC2.
- **Today's closest thing to "Vitals" text** is `NeedsYouList.jsx` (ticket/project titles), `HealthDashboard.jsx` (check labels/details), and `DashboardHome.jsx`'s project cards (project/repo names) — these are exactly what #878 will re-home into Vitals, so building the redaction against them now means it migrates for free.
- **"Demo hold" / "potholes W0" / "potholes W7" are not defined anywhere accessible from this worktree.** The plan doc the ticket cites (`instance/docs/plans/vitals-v5-2026-10-30.md`) lives in the private `instance/` tree, which is `.gitignore`'d (`.gitignore:96`) and therefore doesn't exist in this git worktree. `grep -ri "demo hold|potholes"` across the whole repo returns zero hits. I cannot build "turns on automatically during the demo hold" without knowing what that trigger is — see Decisions below.
- **AC1 says "private repos," not "all projects."** CONTEXT.md:570-571 and the issue body both scope project-name hiding to private ones, matching the existing `visibility != "PUBLIC"` check. Ticket titles and file names are hidden unconditionally; project identity is hidden only when non-public.
- **No field in `generate.py`/`work_view.py` currently carries a person's name.** "People" (AC1) has nothing concrete to redact yet beyond what might leak through a project's free-text `desc`/`plain` — which `lock_private_projects` already strips for non-public projects, and which this ticket's DOM-scan test should additionally assert against known private names (e.g. from `feedback-no-private-names-in-public-repos`).

## Decisions
<!-- marvin:decisions -->
### demo_hold_trigger: What turns stage view on automatically for "the demo hold"?
- [ ] A: Nothing automatic in this ticket — build only the manual switch, and expose a single function (`setStageView(bool)`) and flag file another ticket can call once "demo hold" itself is defined/built.
- [ ] B: Treat "demo hold" as a manual pre-demo step Gil takes himself (describe it here) and wire this ticket's switch to that exact action.
- [ ] C: Detect it automatically (e.g. macOS screen-recording/mirroring API) — bigger scope, flag as a follow-up ticket instead of blocking this one.

### redacted_label_text: What replaces a hidden ticket/file/project name?
- [ ] A: Generic kind + dedupe count, matching `anonymize_machines`'s existing style (e.g. "Ticket 1", "Project 2").
- [ ] B: No label at all — tooltip/tray shows only colour and shape, no text.

<!-- end marvin:decisions -->

## Tests to write first

1. **DOM scan, manual switch on** (`brain-map/tests/stage.test.mjs`, Playwright harness like `labels.test.mjs`/`work.test.mjs`): seed real-looking ticket titles, file paths and a non-public project name via `window.updateTreeData`/`window.__map.applyWork`/`window.triggerActivity`, turn stage view on, assert `page.content()` contains none of the seeded strings.
2. **Shapes/colour/motion unchanged**: same seeded page, assert `window.__map.workers()`/`.workProjects()`/`.legendRows()` node `cat`/colour/`id` values are identical stage-on vs stage-off (only text differs).
3. **Tooltip and hover label redacted** (ticket's own break-it case): hover-trigger path (`#tooltip .name`/`.desc`) contains no seeded identifying text while stage view is on.
4. **A new event arriving while stage view is on** (ticket's own break-it case): turn stage view on, *then* push a fresh `triggerActivity`/`applyWork` call with a new seeded title/file, assert it renders redacted — proves the gate is checked per-call, not only at a stale snapshot.
5. **Toggle flips live without reload**: call `window.setStageView(true)` then `(false)` on an already-loaded page (no navigation) and assert text reappears/disappears each time — the wallpaper can't reload mid-demo.
6. **Private project predicate reused correctly**: a PUBLIC project's name survives stage view; a non-PUBLIC project's does not (mirrors `test_private_projects_are_locked_nodes` in `test_export_snapshot.py:141`).
7. **Empty/malformed data**: `applyWork({})`, `applyWork({workers: null})`, a worker with no `name`/`desc` field, a tree node with no `desc` — redaction code must not throw (mirrors the "re-serialised so nothing can break out" discipline in `Activity.swift`).
8. **Huge input**: a worker list with hundreds of entries and an 8 KB ticket title — redaction stays O(n), no truncation crash.
9. **Dashboard components, each dependency**: `NeedsYouList.jsx`, `HealthDashboard.jsx`, `DashboardHome.jsx` project cards each render redacted text when the stage-view IPC flag is on, and unredacted when off or when the IPC call fails (fail-soft, matching `readPrefs`'s fail-to-default behaviour in `prefs.js:12-22`).
10. **Repeats/concurrency**: two rapid toggle clicks in the dashboard UI (mirroring `ParallelToggle`'s existing double-click concern) settle on the last-clicked state, no lost write to the flag file.
11. **Wrong permissions / stale state**: flag file unreadable or containing garbage JSON — both DesktopLive and the dashboard fail soft to stage-off (never crash, never silently stay stage-*on* when the file can't be read, since that would leak data believing it's hidden — actually: fail soft to stage-**on** is the safe default only if already on; on first read with no file, default off, matching today's behavior change being opt-in).
12. **A person's mistake**: toggling stage view off mid-demo while new seeded data is still flowing — no crash, text reappears immediately (symmetric with #5).

## Task List

1. Add a small shared flag file (e.g. `~/.claude/stage-view.json`, `{"on": bool}`) and a tiny pure read/write helper, modeled on `dashboard/electron/main/prefs.js`'s known-key/known-type guard.
2. In `brain-map/template.html`: change `STAGE` from a load-time `const` derived from `location.search` into a mutable flag read at load (`?stage=1`) and settable live via a new `window.setStageView(bool)`, mirroring `window.triggerActivity`/`window.applyWork`'s existing calling convention.
3. Gate the few text-construction sites in `template.html` on `STAGE`: the tooltip builder (`#tooltip .name/.plain/.desc/.edges`, ~lines 143-156 render path), the tray label builder (line ~685, drop the ` · filename` suffix entirely and genericize `node.name`), the edge label builder (line ~823, drop `"touched " + f`). Reuse `anonymize_machines`'s "kind + dedupe count" idiom for the generic replacement text (pending Decision `redacted_label_text`). Keep the non-public-project predicate from `lock_private_projects` for project nodes; redact ticket/file text unconditionally.
4. Expose test seams on `window.__map` for the new behaviour (a stage-aware accessor for tray/tooltip text), matching the existing `window.__map.workers()`/`.legendRows()` pattern in `work.test.mjs`.
5. In `brain-map/DesktopLive/`: add a watcher on the new flag file (reusing the existing watch set-up for `activityURL`/`workURL`/`networkURL` in `main.swift`) and a `stageCall(text:) -> String?` helper mirroring `workCall`/`activityCall` in `Activity.swift`, pushing `window.setStageView(...)` into the page on change — no polling.
6. Add the equivalent read for the Linux wallpaper (`desktop-live-linux`) if it shares the same watch mechanism — confirm during implementation; if it has no live-push channel at all yet, note that as an existing gap, not one this ticket need fix.
7. Add an Electron IPC module (e.g. `dashboard/electron/main/stage_view.js`) to get/set the flag file, exposed as `window.api.stageView.get()/set(bool)`, following the `dispatch.getConcurrency/setConcurrency` pattern `ParallelToggle.jsx` already uses.
8. Add `StageViewToggle.jsx` (same switch/`role="switch"` pattern as `ParallelToggle.jsx`) and place it in `ActivityBoard.jsx` alongside `ParallelToggle` as the toggle's home until Vitals (#878) exists.
9. Add one small shared pure helper (e.g. `dashboard/src/lib/stage_view.js`) with a `redactLabel`-style function, reused by `NeedsYouList.jsx`, `HealthDashboard.jsx`, and `DashboardHome.jsx`'s project cards, each reading the same `window.api.stageView.get()` flag.
10. Wire whatever the Decision on `demo_hold_trigger` resolves to (minimum: expose the single `setStageView`/flag-file hook for a future ticket to call).
11. Write the tests listed above first (`brain-map/tests/stage.test.mjs`, Swift `StageTests.swift` beside `ActivityTests.swift`, dashboard `dashboard/test/stage_view.test.js` + a DOM test following `needs_you_list_dom.test.jsx`'s convention), then implement against them.
12. Update CONTEXT.md's Stage view entry (line 570-571) only if implementation reveals the definition needs sharpening (e.g. the exact redaction scheme chosen); otherwise leave it, since it already matches scope.