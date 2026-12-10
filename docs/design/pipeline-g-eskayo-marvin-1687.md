Good — PR #1672 is already merged into this branch's history, so the "Blocked by #1670" gate is satisfied; this ticket can proceed now.

I have what I need. Here's the plan.

## North-star fit

- **Reuses:** the only existing context in this dashboard, `ScrollPlaces.jsx` (`AreaContext = createContext(null)`, `useContext` accessor returning safely via `?.` when no provider is present). The new `WorkshopContext` copies that exact shape: a plain `createContext`, a thin `Provider` re-export, and a hook that degrades to safe no-ops outside a provider — no new pattern invented. It also reuses PRD #1676's own "one list" idea (item 18, applied to WezTerm) for Workshop's sections, so a future section is one new file plus one entry in an array, never an edit to a shared block.
- **Simplest sufficient approach:** a pure mechanical split — one React context carrying exactly `{ feed, now }` (the fields the PRD names: projects, a future "helper tabs" field, now, reload all live inside `feed`), not five separate contexts or a state-management library. `WorkshopTab.jsx` stays as a thin compatibility re-export (default `WorkshopTab`, named `useWorkshopNow`, `WorkshopNow`, `clock`) so every existing importer (`App.jsx`, `WorkshopItem.jsx`, both test files) needs zero changes — confirmed by grep, nothing outside `WorkshopTab.jsx` imports the other now-internal names (`metaFor`, `leftLabel`, `queueReason`, `useOpenItem`, etc.).
- **Resources:** no new dependency, no new build step; the change is a file-boundary move of existing logic, so token/compute cost is the diff size, not new runtime work. Rendering cost is identical (same component tree, same props computed, just sourced from context instead of threaded props).
- **Capability:** this is infrastructure for other agents, not Gil-facing behavior — it removes a conflict hotspot so four or five parallel Workshop PRs stop colliding, which is more capability for MARVIN's own build pipeline, not something that changes what Gil sees or does by hand.
- **Ticket's own stated fit** ("A pure restructure. The Workshop carry-overs and grouped review build on it.") checks out against the code: `WorkshopTab.jsx` today is one 371-line file where Row's props list and the single import line are exactly the two hotspots PRD #1676 names, confirmed by reading the file.

## Files touched

- `dashboard/src/components/WorkshopTab.jsx` — shrinks to: `useWorkshopNow` (unchanged, stays — it's the feed-loading hook, not UI split), `WorkshopControl` (unchanged, stays — not part of the named hotspot), the default `WorkshopTab` export (now composed from `./workshop/item_link.js`), and re-exports (`WorkshopNow`, `clock`) so `App.jsx`, `WorkshopItem.jsx`, and both test files need no edits.
- `dashboard/src/components/workshop/` (new):
  - `WorkshopContext.jsx` — `createContext`, `Provider`, `useWorkshopFeed()` hook; default value is safe no-ops (`reload: () => {}`), following `ScrollPlaces.jsx`'s exact pattern.
  - `Row.jsx` — `Row`, `Chip`, `VERB_TONE`, `BAR`, `SAID_BY_VERB`, `queueReason`, `metaFor`, `leftLabel`, `rightLabel`, `clock` (moved verbatim); reads `now`/`reload` from context instead of props.
  - `Section.jsx` — generic `Section`, `ShowAll`, `Box`, `Empty`, and a shared `RowList` (shownRows + rows + ShowAll) so the five section files don't each re-duplicate that wiring.
  - `sections/StuckSection.jsx`, `YourMoveSection.jsx`, `MarvinSection.jsx`, `UpNextSection.jsx`, `WaitingSection.jsx` — each the exact JSX block moved out of `WorkshopNow`'s current return, each independently renderable from just `{ data, ui, onOpen, stale }`.
  - `WorkshopNow.jsx` — the Now view: owns `sectionState`/`ui`, wraps children in `WorkshopContext.Provider`, composes the five sections from one ordered array plus the stale banner and footer line.
  - `item_link.js` — `useOpenItem`, `openHandler(setTarget, navigate)`, `pickHandler(navigate)` (the "item page link logic").
- `dashboard/test/workshop_now.test.jsx` — expected **no edits**: every name it imports (`WorkshopNow` from `WorkshopTab.jsx`; `readSectionState` etc. from `workshop_feed.js`; `machineNames`) keeps resolving through the same paths. I'll correct the ticket's listing of this file as something to touch if, after the move, it turns out truly untouched — stated now as the working assumption, verified by running the suite unmodified.

## Decisions

None needed — no open design question requires the owner's choice. The "clear error vs. safe defaults" fork in "How we'll try to break it" is resolved by precedent: `ScrollPlaces.jsx` already answers it for this codebase (safe defaults via a `null`-default context), so this PR follows that rather than introducing an inconsistent second convention.

## Tests (written first)

1. **Outside the provider → safe defaults, no throw.** Render `Row` and each `sections/*` component directly, with no `WorkshopContext.Provider` wrapping them — assert no exception and that output renders with a no-op reload (clicking Approve/Deny doesn't crash) and a usable `now`.
2. **Nested providers: inner value wins.** Two nested `WorkshopContext.Provider`s with different `now`/`reload`; a `Row` inside the inner one must use the inner value (documents the contract other sections rely on).
3. **Feed reloads mid-render / repeated renders don't use a stale closure.** Render `WorkshopNow` twice in sequence with two different `feed.reload` functions; assert the row wired to Approve/Deny calls the *second* `reload`, not a captured first one.
4. **Keyboard handling pinned on the extracted `Row` in isolation** (Enter/Space open a PR row; a nested Approve/Deny keydown doesn't bubble) — same assertions as the existing suite's lines ~767–813, now also exercised directly against `workshop/Row.jsx` so the contract is pinned at the unit it now lives in.
5. **Two sibling features don't touch the same lines.** Each of the five `sections/*` files is imported and rendered alone, with a minimal fixture touching only its own slice of `data.sections`, proving none of them imports or depends on a sibling section file.
6. **Malformed input per component.** `Section`/`RowList` given a non-object `ui.state`, an undefined `data.sections.X`, or a `null` list — doesn't throw (mirrors the existing "throwing storage" case, now targeted at the extracted piece directly).
7. **Each dependency failing.** `window.api` absent/undefined, and a context `reload` that itself throws when called — rendering still succeeds (the throw only surfaces on click, out of Row's render path).
8. **Full existing suite, unmodified.** Run `dashboard/test/workshop_now.test.jsx` and `workshop_item.test.jsx` as-is after the split — must pass with zero edits to either file.
9. **Byte-identical Now-view snapshot.** Capture `renderToStaticMarkup` output for the existing `snapshot()` fixture, the empty-feed fixture, and the 300-PR fixture, before and after the refactor, and diff them literally (a one-time verification during implementation, not a new permanent test, since the existing suite already pins the behavior that matters long-term).

"Wrong permissions" and "stale state" from the general misuse checklist don't add a new case here: this ticket has no permission concept of its own, and "stale state" is already exercised by the existing GitHub-unreachable tests, which stay unmodified and must keep passing (case 8).

## Task List

1. Add `dashboard/src/components/workshop/WorkshopContext.jsx` (context + provider + `useWorkshopFeed`, safe-default pattern from `ScrollPlaces.jsx`).
2. Write tests 1, 2, 6, 7 against the new context/`Row` module (red first).
3. Move `Row`, `Chip`, `VERB_TONE`, `BAR`, `SAID_BY_VERB`, `queueReason`, `metaFor`, `leftLabel`, `rightLabel`, `clock` into `dashboard/src/components/workshop/Row.jsx`, wiring `now`/`reload` from context; fix relative import paths (`../MrReview.jsx`, `../../lib/next_step.js`).
4. Move `Section`, `ShowAll`, `Box`, `Empty` into `workshop/Section.jsx`; add the shared `RowList` helper.
5. Write test 4 (keyboard) and test 5 (section independence) against the moved/new pieces.
6. Extract each of the five section blocks verbatim into `workshop/sections/*.jsx`.
7. Build `workshop/WorkshopNow.jsx`: owns `sectionState`, wraps in the context `Provider`, composes the five sections from one ordered list, keeps the stale banner and footer paragraph.
8. Write test 3 (reload-identity-not-stale) against the rebuilt `WorkshopNow`.
9. Build `workshop/item_link.js` (`useOpenItem`, `openHandler`, `pickHandler`), moved verbatim from the current `WorkshopTab.jsx`.
10. Rewrite `dashboard/src/components/WorkshopTab.jsx` as the thin composition root + re-export surface (`WorkshopNow`, `clock`, `useWorkshopNow`, default `WorkshopTab`).
11. Run the full existing `workshop_now.test.jsx` and `workshop_item.test.jsx` suites unmodified (test 8) and fix the implementation (never the tests) until green.
12. Capture and diff the before/after render snapshots (test 9) for the three fixtures; confirm byte-identical.
13. Run the full dashboard test suite (not just Workshop) to catch any missed importer, per the "full suites before a hand-merge" rule.