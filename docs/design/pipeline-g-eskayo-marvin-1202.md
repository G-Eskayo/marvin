## North-star fit

**Reuses:** `dashboard/src/components/CompletedView.jsx`'s `match()` function (lines 39-41) — the exact shape of this problem already exists in the codebase: a lowercased, trimmed query tested with plain `.includes()` against a blob built from `#${number} ${title} ${labels.join(' ')}`. I reuse that pattern verbatim rather than inventing a tokenizer or a regex-based matcher, and rather than reaching for DocsExplorer's heavier multi-word-AND FTS-flavoured matcher (`docs_search.js`), which belongs to the different, explicitly-deferred #624/#626 "One search" step 2. I also reuse `workshop_feed.js`'s existing `readSectionState`/`patchSectionState`/`writeSectionState` and `SHOWN_ROWS`/`shownRows` machinery untouched — search is designed as a pure overlay that never writes to that saved state, so "restore on clear" falls out for free instead of needing new restore logic.

**Simplest sufficient approach:** one pure function, `searchWorkshop(query, items)` (the exact seam the ticket asks for), plus a thin `filterSections(sections, query)` wrapper that calls it once per section. No new index, no new IPC, no new component file — the input lives inline in `WorkshopNow`, the one place that already owns the Now view's rendering and its section/collapse state.

**Where it spends/saves:** zero new GitHub calls or IPC (pure client-side filter over data already in `feed.now`); a per-item search blob is cached in a module-level `WeakMap` keyed by item object identity, so a 1000-item keystroke only pays string-build cost once per item per feed-reload, not once per keystroke — keeps the ticket's 16 ms/keystroke budget by construction rather than by hoping V8 is fast enough.

**Phone-OS direction:** neutral — a presentational dashboard feature, not infrastructure.

**More capable, not more passive:** directly serves it — this is the fix for the real incident (#1198/#1201 buried behind "Show all"), letting Gil find his own work himself instead of scrolling or asking MARVIN to look it up.

**Ticket's own stated fit:** the ticket doesn't state a north-star fit itself (only Purpose/north-star 3 and 1 in its body), which checks out against the code: north star 3 (owner finds his own work at once) and 1 (no new GitHub calls, confirmed above).

## Decisions

One real gap surfaced during research that I won't guess silently:

```markdown
## Decisions
<!-- marvin:decisions -->
### new-group-owner-move: "New since you last looked" also covers items "newly owner-move" since the last look. Tickets have a reliable `updatedAt` for this; open PRs carry no such timestamp in the data the dashboard already loads (confirmed by reading `dashboard/electron/main/mr_review.js` — no `updatedAt` field on a PR card). How should v1 handle the "newly owner-move" half of the requirement?
- [x] A: Ship "created since last looked" only for v1 (tickets, PRs, proposals — all have reliable `createdAt`). Defer "newly owner-move" to a follow-up ticket once a per-item last-step-owner snapshot exists to detect it properly, rather than approximate it with `ticket.updatedAt` for tickets only and nothing for PRs (inconsistent, flaky signal) (recommended)
- [ ] B: Approximate "newly owner-move" now using `ticket.updatedAt` for tickets, with PRs falling back to their own `createdAt` (so a PR just opened still counts, but a PR that *became* the owner's move days after opening won't show as new)
```

## Tests (written first)

In `dashboard/test/workshop_feed.test.js` (new, pure — no DOM, matching this file's existing test style), for `searchWorkshop`/`filterSections`:

1. Matches a ticket by bare number (`1198`), by `#1198`, and by qualified `marvin#1198` (repo short name + number), even when it sorts 63rd in its section — the literal acceptance-criteria case, built on a 150-item fixture.
2. Matches a word inside a title, case-insensitively (`"fix"` matches `"Fix the thing"`).
3. Matches a label (`p1`, `needs-info`) and a project-style label (`project:seal`) on both a ticket item and a PR item.
4. Matches by project/repo chip alone (typing the catalog id or repo name with nothing else).
5. Empty string, whitespace-only string: returns every item unfiltered (no active-search state), no throw.
6. Regex-special input (`.*`, `(`, `\`, `[a-z`) is treated as a literal substring (no throw, matches only if that literal text actually occurs — assert on a crafted item whose title contains the literal string, and on one that doesn't).
7. `#` alone, `0`, a negative number (`-5`), `marvin#` with no number: no throw, each treated as plain literal text (assert specific, deterministic match/no-match outcome, not just "doesn't throw").
8. 1000-item fixture: `filterSections` over all sections completes in <16 ms (measure with `performance.now()`, repeat a few keystrokes reusing the same `items` array to also prove the blob cache is doing its job — second and third call must not be slower than the first).
9. `filterSections(sections, '')` returns `null` (the "no active query" signal the component uses to fall back untouched) — this is what makes "clearing restores each section's collapsed/Show-all state" true by construction; assert directly rather than through the component.
10. A section with zero matches comes back as an empty array (caller decides to hide it), never `undefined` or dropped.
11. Calling `searchWorkshop` twice with the same `items` array and different queries never mutates the input array or any item in it (deep-equal before/after).
12. A proposal item (no `repo`, no `labels`) is still searchable by its title and matches a literal `"proposal"` query, without throwing on the missing fields.

In `dashboard/test/workshop_now.test.jsx` (existing file, `renderToStaticMarkup`, following its established fixture builders):

13. Rendering `WorkshopNow` with a seeded non-empty query (`defaultQuery` prop) and a snapshot where a match exists in `stuck`, `yours`, `marvin`, `next` and `waiting`: every one of those sections renders fully expanded, with **no** `data-testid="show-all"` button and **no** "N more ready" button, even though the fixture has more than `SHOWN_ROWS`/1 items in each.
14. Same seeded-query render, but with a section (say `waiting`) that has zero matches: that section's markup (header and all) is entirely absent — not rendered collapsed, not rendered with an "Empty" message.
15. Seeded query with zero matches anywhere: every section is absent; one visible "nothing matches" message instead (not a silent blank page — a person who mistyped needs to see that, matching "a person's mistakes").
16. No active query (`defaultQuery` unset/empty) renders byte-for-byte the same markup as today for a fixture that already has existing coverage (regression guard against the refactor of `Section`/`ShowAll` into search-aware helpers) — reuse the existing `snapshot()`/`feedOf()` fixtures from this file for this.
17. `window.api` spy test: construct a `window.api` where every method is a `vi.fn()` that throws if called, render `WorkshopNow` with a seeded query against a `feed` built from static fixture data (no api involved in building it), assert none of the spies fired — the literal "no GitHub call or IPC beyond what's loaded" criterion.
18. "New since you last looked": seed `store` (the injected mem-store, like the existing `renderWith(feed, store)` helper) with a saved `lastLooked` timestamp older than one ticket's `createdAt` and newer than the rest; render; assert that ticket's row appears in a new top group (`data-testid="now-new"`) *and* still appears in its normal section (`yours`), even when it's the 63rd item there (reuse the existing "long sections collapse" fixture style, `many(N)`, to place it 63rd).
19. "New since you last looked" group is absent entirely when nothing qualifies (empty store / nothing newer than `lastLooked`), and absent when `lastLooked` was never saved before but mustn't crash (first-ever open: the group doesn't show everything as "new" — guard against treating "no saved value" as "everything is new").
20. Keyboard/a11y, checked on the static markup: the input has `aria-label`, the clear control has an accessible name (`aria-label="Clear search"` or equivalent), and — when a query is seeded — an `aria-live="polite"` region exists stating the match count, so a screen-reader user hears results update without relying on color.

Not independently unit-testable given this project's SSR-only (`react-dom/server`) test convention (no jsdom/RTL — confirmed in `dashboard/vitest.config.js`'s own comment), so covered by code-structure guarantees plus a manual run-through instead of an automated test:
- `/` and `⌘F` focusing the box, Escape clearing it, and the clear-✕ button's click handler: all trivial one-line handlers; `/` is guarded to no-op when an editable element already has focus (so typing a literal `/` into the box still works) and `⌘F` always `preventDefault`s Electron's native find-in-page.
- "The feed refreshes mid-query, the query stays": guaranteed structurally by keeping `query` in `WorkshopNow`'s own `useState`, never derived from or reset by the `feed`/`now` props — verified by code review of the diff, not by a two-call SSR comparison (which can't observe state persisting across re-renders of the *same* instance).
- These, plus the `<900px` screenshot and full keyboard tab-order, get verified live in the running app (see Task List step 8) before this is reported done, per the UI-testing rule.

## Task List

1. `dashboard/src/lib/workshop_feed.js`: add `blobOf(item)` (module-level `WeakMap` cache; folds in number/`#number`/`repo#number`, repo short name, `item.project`, `item.title`, `item.priority`, and `ticket.labels`/`pr.labels`/the literal word `proposal`), `searchWorkshop(query, items)`, and `filterSections(sections, query)` — all pure, matching tests 1–12.
2. `dashboard/src/lib/workshop_feed.js`: add `LAST_LOOKED_KEY`, `readLastLooked(storage)`/`writeLastLooked(storage, now)` (thin wrappers over the existing `readSaved`/`writeSaved`), and `newSinceLastLooked(items, lastLooked)` — items whose `since` is after `lastLooked`, returned newest-first; `null`/missing `lastLooked` yields `[]`, never "everything" (test 19).
3. `dashboard/src/components/WorkshopTab.jsx` — `WorkshopNow`: add `query` state (plus optional `defaultQuery` seam for tests), the inline search input + ✕ clear control + `aria-live` match-count region at the top of the view, and the global `/`/`⌘F` focus listener scoped to this component's mount lifetime.
4. `WorkshopNow`: thread `filterSections(data.sections, query)` through `Section`/`ShowAll`/the `next` block/the `waiting` block so that, when non-null, every section renders fully open with no `ShowAll`/"more ready" control and hides entirely when its filtered list is empty; when `null`, behavior is byte-identical to today (tests 13–16).
5. `WorkshopNow`: capture `lastLooked` once per mount (read-then-immediately-rewrite-to-now, per the design above so "opening it clears the group" means *next* open), render the "New since you last looked" group above `Stuck` using `newSinceLastLooked`, reusing the existing `Row` component with each item's own real section for styling (tests 18–19).
6. Wire the zero-matches-anywhere message (test 15) and the a11y attributes (test 20).
7. Write and land tests 1–20 before/alongside the above per TDD, plus the regression check (test 16) against the existing fixtures in `workshop_now.test.jsx`.
8. Manually verify in the running dashboard (`run` skill): type `1198`-style/`#`/label/project queries, Esc and ✕ clearing, `/`/⌘F focusing, tab order and screen-reader labels, a feed refresh mid-query, and the "New since you last looked" group with a real saved `lastLooked`; capture and `marvin-show` two screenshots (normal width and <900 px) for the PR.