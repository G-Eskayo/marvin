## North-star fit

**Reuses before adding anything new:** `dashboard/src/main.jsx` is already the single bundle entry for *both* the main window and `marvin-show` windows (it branches on `#show=` and already imports `./index.css` once, dashboard-wide) — the font-loading gap the Decision creates is fixed by adding one side-effect import there, not by inventing a new "theme bootstrap" module. The reply itself reuses `lib/owner_decisions.py`'s `ADDRESSED_MARKER` constant (`<!-- marvin:decisions-addressed -->`) and the reply shape documented in `docs/agents/decisions-format.md` — no new convention. The regression test reuses the existing declarative Vitest style already in `dashboard/test/apply_theme.test.js` and `dashboard/test/tailwind_config.test.js` (read the real source file, assert on its content) rather than adding a new lint harness.

**Simplest sufficient approach:** I verified line-by-line that two of Option C's three visible effects (square corners, pure-black window background) are **already built and already dashboard-wide** in the current diff — `dashboard/tailwind.config.js`'s `borderRadius` override and `dashboard/index.html`'s `bg-[#000]` body class apply to the whole app already (App.jsx's root `<div>` carries no covering background of its own, and `main.jsx` is the one entry for every window). The only genuine gap is the **third** effect: the Share Tech Mono *webfont file* (`@fontsource/share-tech-mono/400.css`) is still imported only inside `BootSequence.jsx` and `ShowWindow.jsx`, so `tailwind.config.js`'s global `font-mono` utility has no font to render anywhere else — this is the design doc's own flagged task 10, left undone "per the Decision" until the Decision came back. Doing the minimum (move one import, fix stale comments, resolve the design doc's open question, write one regression test) is smaller and more honest than re-deriving a theming rewrite nobody asked for.

**Where it spends/saves:** a ~5-line diff plus one new test, versus the much larger (and explicitly out-of-scope) alternative of chasing the Draft PR's six separate code-review findings, which belong to the normal builder/reviewer loop, not to this owner-decisions ticket.

**More capable or more passive:** this is pure plumbing for a look decision the owner already made; it doesn't automate any further judgment call of his.

**Existing decision not contradicted:** none of CONTEXT.md's recorded decisions touch theming/fonts/window backgrounds; nothing here overrides a recorded decision.

## Decisions

No Decisions section is needed for this ticket. The owner already answered the only open question (`scope: C`) on PR #1594. The "earlier answer" flagged by the scan (`instance/docs/plans/1479-low-priority-builds-2026-12-02.md:237`, id `scope`) is a different question under a coincidentally-reused id — that doc's `scope` asks *which dispatched jobs get the low-priority test wrapper* (ticket/test/bench jobs vs. every job); it has nothing to do with terminal styling. Per the ticket's own instructions this gets **kept, with a stated reason** in the PR reply, not amended and not escalated.

## Tests to write first

Most of the standard misuse checklist doesn't bite on a process ticket whose only code change is "load one font file earlier." I'm stating that plainly rather than inventing contrived tests, per each category:

1. **The actual contract (new test):** `dashboard/src/main.jsx` imports `@fontsource/share-tech-mono/400.css` at module scope — so `font-mono` renders real glyphs regardless of which tab/window is mounted. Add to a dashboard test file (new `dashboard/test/main_entry_font.test.js`, reusing `tailwind_config.test.js`'s "read the real source file" pattern): read `main.jsx`'s source, assert it contains the import.
2. **Person's mistake / stale state (regression guard):** assert `BootSequence.jsx` and `ShowWindow.jsx` no longer import `@fontsource/share-tech-mono/400.css` directly (so a future hand-edit can't silently reintroduce a duplicate, component-scoped copy that masks the root-level one going missing).
3. **Malformed/missing input:** N/A — no new file is read at runtime; this is a static ES-module import, nothing to feed malformed data into.
4. **Each dependency failing:** N/A — `@fontsource/share-tech-mono` is already an installed dependency used elsewhere in the same PR; no new dependency risk.
5. **Repeats/concurrency:** N/A — ES module side-effect imports are evaluated once and are idempotent; nothing to race.
6. **Wrong permissions / stale state (process-level, not code):** verified by hand, stated in the reply: the tailwind/index.html pieces of Option C are already built and dashboard-wide (no commit needed there); only the font-loading piece was actually missing.
7. **"Notes contradict a chosen option" / "PR changed since the decision"** (the ticket's own two break-it bullets): both checked by re-reading the PR's current diff and code-review notes before acting (done above) — no contradiction found; the `tailwind.config.js` finding that *looked* like a contradiction is resolved, not contradicted, by Option C.
8. **Unparsed/unaskable decisions gate:** the PR reply contains no new `## Decisions`/`## Open questions` heading, so `bin/gh`'s `DECISIONS_NOT_ASKABLE`/`DECISIONS_UNPARSED` checks don't trigger; verified by using the exact marker string from `lib/owner_decisions.py:49`.

## Explicitly out of scope (flagged, not silently fixed or silently ignored)

The Draft PR's six must-fix code-review findings (the `await`-missing bug in `BootSequence.jsx`/`ShowWindow.jsx`'s `applyTheme` calls, the packaged-build path-resolution bug in `theme.js`/`index.js`, the fake assertions in `theme_helper.test.js`, and `gen_baseline.test.js` being a script disguised as a test) are **not** Decisions — they're code review, and none of them block carrying out Option C: the background is already `#000` via a static CSS/HTML fallback that doesn't depend on the buggy JS call, and the packaged-build fallback happens to land on the same `#000` value anyway. I verified this rather than guessing. The reply will say plainly that these remain for whoever reworks this Draft PR next.

## Task List

1. `dashboard/src/main.jsx`: add `import '@fontsource/share-tech-mono/400.css'` (the single entry point for both the main window and `marvin-show` windows), completing the one actually-missing piece of Option C (MARVIN Term dashboard-wide).
2. `dashboard/src/components/BootSequence.jsx`: remove the now-duplicate `import '@fontsource/share-tech-mono/400.css'`; reword the stale `(Option A scope: boot/show only)` comment on the `applyTheme` `useEffect` so it no longer names an option that wasn't chosen.
3. `dashboard/src/components/ShowWindow.jsx`: same two edits (remove duplicate import, reword the same stale comment).
4. `dashboard/src/lib/apply_theme.js`: reword the docstring's `(Option A scope: already-themed surfaces only)` parenthetical for the same reason.
5. Add `dashboard/test/main_entry_font.test.js`: assert `main.jsx` imports the mono font and that `BootSequence.jsx`/`ShowWindow.jsx` no longer do (tests 1–2 above).
6. `docs/design/pipeline-g-eskayo-marvin-1489.md`: mark the `scope` Decision `- [x] C`, add a one-line "Resolved (2026-12-15): C, per the owner's answer on PR #1594" note.
7. `docs/design/pipeline-g-eskayo-marvin-1489-tasks.md`: mark task 10 done (font import moved to the app root) and note tasks 6–9 as already satisfied dashboard-wide under C.
8. Retake and pin PR #1594's screenshots to the new commit, using the repo's existing evidence-capture path (the same one that failed in the build's own run, per `dashboard/scripts/workshop_evidence.mjs`/`pr_ticket_evidence.mjs`) — required by acceptance criterion 4.
9. Run the dashboard Vitest suite (at minimum `apply_theme.test.js`, `tailwind_config.test.js`, `show_window_view.test.jsx`, the new font test) to confirm nothing else moved.
10. Push the commit to `pipeline/g-eskayo/marvin#1489`, then reply on PR #1594 with `<!-- marvin:decisions-addressed -->`: what changed (naming the commit), that Option C's background/corners were already built and only the font-loading gap needed a commit, that the `instance/docs/plans/1479-...md:237` `scope` entry is kept as-is because it's an unrelated question under a reused id, and that the PR's six code-review findings remain untouched and out of this ticket's scope.