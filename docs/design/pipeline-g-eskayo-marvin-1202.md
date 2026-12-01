## North-star fit

**Reuses:** `workshop_feed.js`'s existing saved-state pattern (`readSaved`/`writeSaved`, mirrored by `readSectionState`/`writeSectionState`/`patchSectionState`) for the new `lastLooked` persistence; `WorkshopNow`'s existing `Section`/`Box`/`Row`/`Empty`/`ShowAll` components and the `shownRows`/`sectionState` collapse model for rendering filtered and "new since" rows; `DocsExplorer.jsx`'s search-input styling and Escape-clears pattern (`dashboard/src/components/DocsExplorer.jsx:1075-1081`); `PdfView.jsx`'s `onKeyDown` ⌘F-focus idiom (`PdfView.jsx:173-179`) and `ImageViewer.jsx`'s `window.addEventListener('keydown', …)` lifecycle idiom, for the `/`/⌘F global focus. `buildNow`'s flat `items` list (`next_step.js:173-246`) is the only data source — no new GitHub/IPC call (north star 1).

**Simplest sufficient approach:** one pure matcher (`searchWorkshop(query, items)`, literal substring `.includes()` on a lower-cased haystack — never `RegExp`, so regex-special input can't throw by construction) plus one pure "what to show" function (`workshopView`) that the thin JSX layer consumes. No new abstraction layer beyond what the file already has per-section; each existing section block gets a small `active`-gated tweak rather than a new generic component, matching the file's existing bespoke-per-section style.

**Cost:** zero new GitHub/IPC traffic; filtering is O(items) string scans against data already in memory, with a `WeakMap` cache so repeated keystrokes over an unchanged `items` array don't rebuild haystacks.

**Phone-OS direction:** incremental — a feature Gil reaches from the one dashboard he already has open, no new surface.

**More capable or more passive:** more capable — it answers Gil's own stated problem (found #1198/#1201 too late) by letting him find anything himself in seconds, and separately surfaces what's new since he last looked, rather than MARVIN silently re-ranking "Your move" for him.

**Testability note (why I'm not building this the way the first 3 attempts might have):** this repo's dashboard tests run under `vitest` with no DOM/jsdom — every existing test renders via `react-dom/server`'s `renderToStaticMarkup` (confirmed: no `@testing-library/react`, no `environment: jsdom` in `vitest.config.js`, no simulated clicks anywhere in `workshop_now.test.jsx`). `useEffect` bodies never run in these tests, and there is no way to simulate typing into an `<input>`. So: all matching/filtering/"new since" logic must live in plain exported functions testable by calling them directly with fixture data (exactly how `metaFor`, `clock`, `shownRows`, `patchSectionState` are already tested in this file) — the JSX layer only wires state to those functions. The `/`/⌘F global-key effect and the visibility/unmount effect that marks "looked" are necessarily untested at the unit level (same as the existing, untested `visibilitychange` effect in `MergeMotion.jsx:230`) — this is existing precedent, not a new gap.

## Decisions

None. All three were ticked by Gil on GitHub (2026-11-09): search box always visible at the top with `/`/⌘F to focus, filtered-in-place results with every match shown, and a "New since you last looked" group added at the top. This plan implements them as recorded. No further ambiguity needs a button.

## Tests first

New/extended file: `dashboard/test/workshop_now.test.jsx` (existing home for Workshop-Now tests).

**`searchWorkshop(query, items)` — pure, no React:**
1. Empty, whitespace-only query → returns `null` (no active filter).
2. 150-fixture-item list: `1198`, `#1198`, `marvin#1198` (and a wrong-repo project qualifier) each find the matching ticket/PR wherever it sits in the input array — AC #1.
3. Title-word match is case-insensitive and matches a word inside a longer title — AC #2.
4. Label match (`p1`, `needs-info`) and project match (`project:seal`, bare `seal`) — AC #2.
5. `.*`, `(`, `\` as the whole query: treated as literal text, never throws, matches only a title containing that literal substring.
6. `#` alone, `0`, negative numbers (`-5`), `marvin#` with no number: never throws, always returns an array.
7. A 10,000+ character query: no throw, returns `[]`.
8. 1,000 synthetic items: filtering (two calls, cold + warm cache) completes well under a generous CI-safe bound (e.g. 50 ms), proving no quadratic blowup.
9. Explicit case-insensitivity: `P1` matches `p1`, `NEEDS-INFO` matches `needs-info`.
10. Proof of "no GitHub call/IPC": call it with a `window.api` replaced by a throwing/recording Proxy — zero calls recorded.

**`newSince`, `readLastLooked`, `writeLastLooked` (workshop_feed.js) — pure:**
11. No saved `lastLooked` (first run) → `[]`, never "everything".
12. 70+ fixture items, one ticket created after `lastLooked.at`: present in the result even though it ranks last in "Your move" — mirrors the owner's own test wording in the ticket comment.
13. An item not in `lastLooked.yoursKeys` that is now in `sections.yours` → included ("newly owner-move"); one already in `yoursKeys` and still in `yours` → excluded.
14. Sort is newest-first by `since`; items with `since === null` (e.g. a proposal) sort last without `NaN`/throwing.
15. An item matching both conditions appears once, not twice.
16. Round-trips through storage like `readSectionState`/`loadSaved`; survives missing/junk/throwing storage (`readLastLooked` → `null`; `writeLastLooked` never throws).

**`workshopView(data, query)` (workshop_feed.js) — pure, the SSR-testable seam for rendering:**
17. `query` empty → identical section arrays/shape to `data.sections` (no behavior change from today).
18. `query` active → every section's array is the full filtered match list (no 10-row cut), and a section with zero matches is absent/empty in the output.
19. Clearing (`query` → `''` again) returns exactly the original unfiltered arrays — proves nothing was mutated.

**`WorkshopNow` rendering (`renderToStaticMarkup`, same priming pattern as existing collapse tests):**
20. The search `<input>` always renders (AC: always visible at the top), with an `aria-label`, a `placeholder`, and a stable `data-testid`; the clear (✕) button is absent when the query is empty.
21. A primed `LAST_LOOKED_KEY` entry with an old `at` plus a newer-than-`at` fixture item renders a closed "N new since you last looked" line above "Stuck"; no entry at all renders no such line (mirrors the existing "waiting" closed-line tests).
22. Keyboard/WCAG smoke: the input and clear button carry `aria-label`s (no color-only state), consistent with the existing `aria-expanded`/`aria-label` checks already in this file.

**Not unit-testable here (documented, not skipped):**
- `/` and ⌘F focusing the input, and marking "looked" on tab-hide/unmount — manual verification in the running app (same class of gap as `MergeMotion.jsx`'s existing `visibilitychange` effect).
- Screenshot of a filtered Workshop at <900 px — manual, attached to the PR via `marvin-show`, not a test.

## Task List

1. [ ] `dashboard/src/lib/workshop_search.js` (new): `export function searchWorkshop(query, items)` — trim/lower the query, return `null` if empty, else literal-substring match against a per-item haystack (`#n`, `project#n`, `repoShort#n`, title, ticket/PR labels, project chip), with a module-level `WeakMap` cache keyed by item for the haystack.
2. [ ] `dashboard/src/lib/workshop_feed.js`: add `LAST_LOOKED_KEY`, `readLastLooked(storage)`, `writeLastLooked(storage, now, yoursKeys)` (mirroring `readSectionState`/`writeSectionState`); add `newSince(items, lastLooked)`; add `workshopView(data, query)` (imports `searchWorkshop`) returning the filtered/unfiltered section shape.
3. [ ] `dashboard/src/components/WorkshopTab.jsx`: in `WorkshopNow`, add `query`/`inputRef` state, render the always-visible search `<input>` + conditional ✕ button at the top (DocsExplorer styling/Escape pattern), and swap every `data.sections.*` read for `workshopView(data, query).sections.*`; when `query` is active, bypass each section's `ShowAll`/collapsed state (full match list, hide empty sections) and restore the persisted `sectionState` behavior unchanged once cleared.
4. [ ] Same file: add the `/`/⌘F global `keydown` effect (window-level, ignore when already typing in the search input for `/`) focusing/selecting the input — reusing `PdfView.jsx`/`ImageViewer.jsx`'s idiom.
5. [ ] Same file: read `lastLooked` once via `useState(() => readLastLooked(store))`; compute `newItems = newSince(data.items, lastLooked)`; render the closed "N new since you last looked" line above "Stuck" (hidden while a query is active); opening it calls `writeLastLooked` with the current time and `sections.yours` keys (the "clears" behavior) and expands the rows (reusing `Row`, passing each item's own `item.step.section`).
6. [ ] Same file: add the mount effect that writes `lastLooked` via `writeLastLooked` on `visibilitychange` (hidden) and on unmount (cleanup), using a ref to the latest `feed`/`store` so the effect's own setup/teardown run once.
7. [ ] `dashboard/test/workshop_now.test.jsx`: add the test blocks above for `searchWorkshop`, `newSince`/`readLastLooked`/`writeLastLooked`, `workshopView`, and the `WorkshopNow` rendering smoke tests.
8. [ ] Run the dashboard test suite (`cd dashboard && npm test`), fix until green.
9. [ ] Launch the app (via the `run` skill), exercise the search box and the "new since" group live, screenshot the filtered Workshop at a normal width and at <900 px, and attach both via `marvin-show` in the PR.
10. [ ] Open the PR against ticket #1202, naming it in the body ("Closes #1202"), no Decisions section needed since all three were already answered on GitHub.