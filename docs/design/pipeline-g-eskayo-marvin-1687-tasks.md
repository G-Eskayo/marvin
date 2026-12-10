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