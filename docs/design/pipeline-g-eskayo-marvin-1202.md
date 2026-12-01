## North-star fit

**Reuses before adding anything new:**
- `dashboard/src/lib/workshop_feed.js`'s `readSaved`/`writeSaved` (from `saved_state.js`) and the junk-tolerant load pattern already used twice there (`loadSaved`, `readSectionState`) — reused for the new "seen" state (last-looked timestamp + per-item owner-move timestamps), instead of inventing a new storage mechanism.
- `dashboard/src/components/DocsExplorer.jsx:1075-1081` — the existing search `<input>` markup/behavior (value/onChange, Escape-to-clear, placeholder styling) — reused verbatim as the Workshop search box's shape.
- `dashboard/src/components/PdfView.jsx:173-179` — the `(e.metaKey || e.ctrlKey) && e.key === 'f'` keydown pattern — reused (plus `/`) to focus the Workshop's own search input, scoped to the tab's own container rather than `window`.
- `dashboard/src/components/MergeMotion.jsx:213-232` — the `document.visibilitychange` sync pattern — reused to decide "open **and visible**" for stamping `lastLookedAt`.
- `buildNow`'s existing `sections`/`SECTIONS` shape (`next_step.js`) is untouched; search and "new" are pure post-filters over its output — no change to the next-step engine itself.
- Test fixtures/helpers already in `dashboard/test/workshop_now.test.jsx` (`snapshot()`, `feedOf`, `renderWith`, `memStore`, the `marvin#1203` "Part of" fixture) are reused rather than rebuilt.

**Why this is the simplest sufficient approach:** no index, no new IPC, no new dependency. Filtering is one pure function doing plain (non-regex) substring checks, plus two small *fixed* regexes used only to recognize a few number-ish shapes (`123`, `#123`, `repo#123`) — the user's query is never compiled into a dynamic `RegExp`, so arbitrary input (`.*`, `(`, `\`) is always literal and can never throw. "New since you last looked" needs exactly one more small, tolerant-of-junk localStorage object next to the two the feed already keeps — no history database, no event log.

**Resource cost:** zero new GitHub calls or IPC (search and the "new" group operate only on what `buildNow` already loaded); filtering cost is O(items) plain string work per keystroke, well under the 16 ms budget even unmemoized at 1,000 items; owner-move bookkeeping runs only when the feed itself refreshes (on a trigger), never on a timer.

**North star 3:** directly fixes the reported failure (a p1 ticket invisible at rank 63) two ways — instant find-by-number/word/label/project, and new/newly-yours items now surface automatically instead of requiring a scroll past 60+ rows. Pure filter/visibility aid — the owner still decides and acts, so this leaves him more capable, not more passive.

**Machine:** none — pure Electron-renderer (dashboard) change, no backend/agent placement question.

---

## Tests to write first

**`dashboard/test/workshop_search.test.js`** (new, pure logic):
1. `1198`, `#1198`, and `marvin#1198` all find a ticket ranked 63rd of 150 fixture items.
2. Title match is case-insensitive and matches a word inside a longer title.
3. Label match (`p1`, `needs-info`) and project match, case-insensitive.
4. Empty / whitespace-only query returns every item unchanged.
5. Very long query and regex-special input (`.*`, `(`, `\`) never throw; matched literally (assert against a title that literally contains one).
6. `#` alone, `0`, negative numbers, `marvin#` with no number: never throw, each asserted to a specific (not-crashing) result.
7. 1,000-item fixture: filtering completes well inside budget (generous CI-safe bound, since a plain substring scan is orders of magnitude under 16 ms).
8. A PR that carries a closed ticket (marvin#1203 fixture) is found by either number.

**`dashboard/test/workshop_now.test.jsx`** additions (rendering):
9. Typing filters in place: every match shown per section (no `SHOWN_ROWS`/"Show all" cut), a section with zero matches disappears (header included).
10. No `window.api` call happens while typing (spy that fails the test if invoked).
11. Esc and the ✕ button clear the query and restore each section's previously-saved collapsed/"show all" state exactly.
12. `/` and ⌘F/Ctrl+F focus the input from elsewhere in the tab; input and clear button have `aria-label`s; tab order reaches the input first.
13. Feed refreshes mid-query (rerender with new items while query state persists): query stays, results update.
14. 860 px: filtered view stays scroll-free (reuses the existing 860 px assertion).

**New-since-last-looked** (pure helpers, own describe block, plus rendering):
15. A ticket created after saved `lastLookedAt` is included, newest first; one created before is excluded.
16. An item first observed as `owner`'s move after `lastLookedAt` is included even if `since` predates it; one already owner's-move before `lastLookedAt` is excluded.
17. 150-fixture case: a ticket filed after `lastLookedAt` appears in the group even ranked 63rd in "Your move".
18. First-ever visit (`lastLookedAt` never saved): group is empty, not "everything is new".
19. Mounting while `document.visibilityState === 'visible'` advances `lastLookedAt`, so a second mount no longer shows the same items as new.
20. Mounting while `hidden` does not advance `lastLookedAt`.
21. Junk/throwing storage for the new "seen" key falls back to empty/no-new, never throws.
22. The "new" group is itself filtered by an active search query and hides when it has zero matches.

---

## Task List

1. Add `dashboard/src/lib/workshop_search.js`: pure `searchWorkshop(query, items)` plus `numberMatches`/`textOf`/`itemNumbers` helpers (fixed, non-dynamic regexes only for number-shape detection; plain `.includes()` for everything else).
2. Extend `dashboard/src/lib/workshop_feed.js`: add `SEEN_KEY`, `readSeenState`/`writeSeenState` (reusing `readSaved`/`writeSaved`), `trackOwnerSince(seenState, items, now)`, `newSince(items, lastLookedAt, ownerSince)`.
3. In `WorkshopTab.jsx`'s `useWorkshopNow()`: after computing `now`, update and persist `ownerSince` via `trackOwnerSince` whenever `now.items` changes; return `ownerSince` alongside the hook's existing fields.
4. In `WorkshopNow`: add search `query` state, the input (reusing the DocsExplorer markup), focus-on-`/`/⌘F/Ctrl+F (reusing the PdfView keydown pattern) scoped to the tab container, Esc/✕-to-clear.
5. Wire search into section rendering: when a query is active, bypass `shownRows`/"Show all"/"N more ready" and the saved collapsed flag per section, hide sections with zero matches, and leave saved state untouched so clearing restores it automatically.
6. Add the "New since you last looked" group: capture the pre-visit `lastLookedAt` baseline in a `useState` initializer, stamp `lastLookedAt = now` on mount/visibility-regain only while `document.visibilityState !== 'hidden'` (reusing the MergeMotion `visibilitychange` pattern), compute the group via `newSince`, render it above "Stuck", and run it through the same search filter as the other sections.
7. Write the tests listed above (`workshop_search.test.js` new; additions to `workshop_now.test.jsx`).
8. Run the dashboard test suite; capture a screenshot of a filtered Workshop at normal and <900 px width via `marvin-show` for the PR.
9. Add a short CONTEXT.md entry (new dated section, matching the existing "Cold store"/"Loops" convention) documenting `searchWorkshop`'s match rules and the "last looked"/"newly owner-move" semantics.