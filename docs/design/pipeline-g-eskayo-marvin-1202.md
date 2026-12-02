## North-star fit

**Reuses:** `next_step.js`'s `buildNow`/`SECTIONS` grouping idiom (`Object.fromEntries(SECTIONS.map(...))`, `next_step.js:240`) for turning a flat item list back into sections; `saved_state.js`'s `readSaved`/`writeSaved` (`dashboard/src/lib/saved_state.js:3,12`) for the "last looked" snapshot, exactly as `workshop_feed.js` already does for `SAVED_KEY` and `SECTION_STATE_KEY`; the `store`/`now` test-seam convention already used by `WorkshopNow` (`WorkshopTab.jsx:233`, `store = storageOf()`); and `DocsExplorer.jsx`'s `<input value onChange onKeyDown={Escape→clear}>` pattern (`DocsExplorer.jsx:1075-1081`) for the search box itself. No new storage mechanism, no new section-ownership concept — I4 (`next_step.js`, ADR 0080) stays the single place that decides a section; search and "New" are pure read-only views over its output, never a second implementation of "whose move is it."

**Simplest sufficient approach:** one pure function, `searchWorkshop(query, items)`, filtering the Now feed's already-built flat `items` list (no new index, no IPC) — literal substring/number matching, no `RegExp` built from user input (so regex-special characters can't throw or do anything but match literally). "New since you last looked" reuses the same `item.key` identity already used for coverage, diffed against a saved snapshot of what was in `sections.yours` last time, persisted the same way `SECTION_STATE_KEY` already is.

**Resources:** zero new GitHub/IPC calls (tested by spying on `window.api`); filtering 1,000 items is plain `.includes()` calls, no regex compilation per keystroke, well under budget. Spends a little localStorage for one more small saved key (last-looked snapshot of keys only, not full items).

**Phone-OS direction:** the owner finds his own work at once (north star 3) without a round trip to GitHub (north star 1); keyboard-first (`/`, ⌘F, Esc) keeps it usable one-handed/narrow.

**More capable, not more passive:** this is pure retrieval of what MARVIN already loaded — it doesn't decide anything for the owner, it just stops 63rd-place tickets from hiding.

**Where it runs:** dashboard renderer process only (no main-process or pipeline change) — no machine choice to make.

One correction to the ticket's own framing: the ticket's purpose section blames two specific swallowed tickets, but the comment thread notes **#1198 was additionally hidden by a *separate*, already-filed bug** (a "Part of #1198" PR swallowing its row) — that bug is out of scope here (filed separately) and this search feature does not need to special-case it; search still finds #1198's PR/ticket row wherever `buildNow` currently places it.

## Interpretations I'm making (not re-asking, per ticket's answered Decisions)

- **Number query parsing:** `^\d+$` (bare number) or `^(prefix)?#(digits)$` (anything before a *single* literal `#`, including empty prefix). This resolves the one real ambiguity — a bare digit string must never be split into "prefix digits + trailing digit" by a greedy regex — by using two anchored patterns instead of one generic backtracking one.
- **Project/repo prefix match** (`marvin#1198`) checks both the catalog chip (`item.project`) and the raw repo's last path segment, so it works whether the owner types the catalog id or the bare repo name.
- **Collapsed sections while searching** are treated as expanded for the duration of the query (otherwise a collapsed section's matches would be invisible, defeating the point); this never touches the saved `sectionState`, so clearing the query shows the exact prior collapsed/"show all" state with no extra bookkeeping.
- **"New since you last looked" scope** = items currently in `sections.yours` (the owner-move section) whose `key` wasn't in the snapshot saved the last time the Workshop tab was mounted. This single rule covers both "created since then" and "newly owner-move" from the Decisions comment, without inventing a new per-item history field `next_step.js` doesn't have. **First-ever use** (no saved snapshot yet) shows an empty New group rather than flooding it with the owner's entire existing backlog — then saves the first snapshot so the rule works from the next visit on. The snapshot updates once per mount (not on every background refresh), matching "the last time the Workshop tab was open and visible."
- **New group respects an active search query** — it's filtered the same as every other section, never a separate code path.

## Tests (written first)

In `dashboard/test/workshop_search.test.js` (new, pure logic, no React — mirrors `docs_view.test.js`'s split from component tests):
1. `1198`, `#1198`, `marvin#1198` each find the matching item in a 150-item fixture where it sits 63rd in its section (the literal AC).
2. Case-insensitive title-word substring match (`finds a word inside a title`); label match (`p1`, `needs-info`, `project:seal`); project/repo match.
3. Empty string and whitespace-only → inactive (returns `null`, not "matches nothing").
4. Very long input (10k+ chars), and regex-special input (`.*`, `(`, `\`, etc.) → treated as literal text, no throw, no unexpected matches.
5. `#` alone, `0`, negative numbers (`-5`), `marvin#` with no digits → no throw, no false match.
6. An item missing `title`/`labels`/`repo`/`project` (bare `{repo, number}` shape, same as `nextStep`'s existing "bare item" test) → no throw.
7. 1,000-item perf test: filtering stays comfortably under the 16 ms/keystroke budget (asserted with CI headroom, noted in the test comment since the strict 16 ms is a UX budget, not a hard CI gate).
8. Coverage sanity: every matched item still belongs to exactly one section when regrouped (no item lost or duplicated by the flat-list → sections regroup).

Extending `dashboard/test/workshop_now.test.jsx` (component + feed, same file the existing Now-view tests live in):
9. A query active: every section shows **all** its matches with no `ShowAll`/`Show all N` cut, and a section with zero matches is absent from the markup entirely (including `yours`/`marvin`, which currently always render with an `Empty` message).
10. Clearing the query (re-rendering with `initialQuery=''`) reproduces exactly the pre-search collapsed/"show all" output for a `store` pre-seeded with mixed section states (nothing was mutated by the search render path) — assert via `store.setItem` call count untouched by the search-only render.
11. No GitHub/IPC call: spy on `window.api.mr`/`activity`/`queue`/`proposals`, render with a query active, assert none were called.
12. A feed update (new `feed` prop, same `initialQuery`) is filtered the same way on the new data — proxy for "the feed refreshes mid-query, the query stays, results update" (documented limitation: this suite has no DOM-event/live-rerender harness — see below).
13. Keyboard/a11y statics: the input has a real `<label>`/`aria-label`, `type="search"`; the clear control has `aria-label="Clear search"` and only renders when the query is non-empty; DOM order puts input → clear button → results (natural tab order).
14. "New since you last looked": no saved snapshot → empty group; a fixture ticket created after a saved `lastLookedAt` and present in `sections.yours` → shows in the group, sorted newest-first by `since`; an item new but in `stuck`/`marvin`/`next`/`waiting` → never in the group; mounting twice (second `store` read reflecting the write from the first) → group empty the second time for the same items; the group is filtered by an active query like any other section.
15. Malformed/stale saved value for the last-looked key (junk JSON, wrong shape) → treated as "no snapshot" (empty group), never a throw — same defensive pattern `loadSaved` already uses for `SAVED_KEY`.

**Stated limitation:** this dashboard's test suite renders with `react-dom/server`'s `renderToStaticMarkup` only (no `@testing-library/react`/jsdom event simulation anywhere in the repo) — so real key-press/typing/focus behavior (the `/`, ⌘F, Esc wiring itself) is not exercised by an automated test, only the pure logic it calls. This matches the existing precedent for every other interactive Now-view feature (section collapse, "Show all") in this same file, which is tested exactly the same way.

## Task List

1. `dashboard/src/lib/workshop_search.js` (new): `normalizeQuery`, number-query parsing (`bareNumber`/`prefix#number`), `matchesWorkshopItem(item, query)`, `searchWorkshop(query, items)`.
2. `dashboard/test/workshop_search.test.js` (new): tests 1–8 above.
3. `dashboard/src/lib/workshop_feed.js`: add `LAST_LOOKED_KEY`, `readLastLooked(storage)`, `writeLastLooked(storage, yoursKeys, now)`, and pure `newSinceLastLook(sections, lastLooked)`.
4. Extend `dashboard/test/workshop_now.test.jsx` with tests 9–15 above (including the new `newSinceLastLook`/last-looked pure-function cases).
5. `dashboard/src/components/WorkshopTab.jsx` (`WorkshopNow`): add the search `<input>` (with label/clear button), an `initialQuery` test-seam prop, the `/`/⌘F global-focus `useEffect` (scoped to this component's mount), the "every section's matches, no cut, hide when empty" render branch, and the New-group render block (above `Stuck`) wired to `newSinceLastLook`/`readLastLooked`/`writeLastLooked`.
6. Build the dashboard, run `scripts/capture_screenshot.mjs` at the default viewport and at a `<900px` width with a query active, show both via `marvin-show`.
7. Run the full dashboard test suite (`npm test` in `dashboard/`) — not just the new file — before opening the PR, per "Full suites before a hand-merge."
8. Open the PR against `G-Eskayo/marvin`, naming ticket #1202, with the two screenshots pinned and no new Decisions section (all three were already answered by the owner on 2026-11-09).