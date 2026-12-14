1. Extract `dependencyRefs`/`openDependencies` from `dashboard/electron/main/board.js:68-81` into a new pure module `dashboard/src/lib/ticket_dependencies.js` (no behavior change); `board.js` re-exports them for its existing callers.
2. Extract `blocksGraph`/`transitiveUnblocks` from `dashboard/electron/main/needs_you.js:74-137` into a new pure module `dashboard/src/lib/unblocks.js` (importing `openDependencies` from step 1's module, keeping `isOpen = t.state === 'OPEN'` exactly); `needs_you.js` imports from it and re-exports both names so `needs_you.test.js`'s import path keeps working unchanged.
3. Write tests 7 and 9 above (extraction regression, `isOpen` behavior-preservation) before touching call sites.
4. In `dashboard/src/lib/next_step.js`'s `buildNow`, build one `blocksGraph` per repo once (alongside the existing per-repo grouping work already done for other sections) and attach `unblocks` (via `transitiveUnblocks`) onto each ticket-type `yours`-section item, reusing a repo→tickets Map built once, not re-filtered per item.
5. Write tests 1-6, 8, 10 above.
6. In `dashboard/src/components/WorkshopTab.jsx`'s `Row`/`metaFor`, render the unblocks count + capped titles on `yours`-section ticket rows when `item.unblocks?.count > 0`, adapting `NeedsYouList.jsx:36-45`'s markup rather than inventing new styling.
7. Implement whichever of Decision `a4-sort` the owner picks; if A, wire `sortRows`/`readSortPreference`/`writeSortPreference` into Workshop's `yours` section; if B, skip.
8. Move `ActivityBanner`'s rendering: give it an `ids` prop (default unset), mount it inside `WorkshopTab.jsx`'s `WorkshopNow` (near the existing `stale` banner, `WorkshopTab.jsx:266-270`) filtered to `['pipeline:breaker', 'deploy:missing:']`, and remove the `ActivityBanner` import/render from `ActivityBoard.jsx` (its third id, `sync:stuck:`, is unrendered anywhere until #878 builds Vitals).
9. Write tests 11-14 above.
10. Change `DispatchStatusBadge`'s `onClick` in `App.jsx:170` from `navigate('health', { view: 'agents' })` to `navigate('workshop')`.
11. Write test 15.
12. Add `ipcMain.handle('show:openInWorkshop', ...)` in `dashboard/electron/main/index.js` mirroring `show:openInDocs` (`index.js:1352-1373`), building `{ repo: item.pr.repo, pr: item.pr.number }` only when `item.pr?.number` is set (checking `.number`, not just `item.pr`, per the #1595 review note); add matching preload entries (`openInWorkshop`, `onOpenInWorkshop`) mirroring `preload/index.js:181,195-199`.
13. In `dashboard/src/components/ShowWindow.jsx`, add an "Open in Workshop" button next to "Open in Docs" (`ShowWindow.jsx:149-151`), shown only when `item?.pr?.number` is set.
14. In `App.jsx`, add `window.api.show?.onOpenInWorkshop?.((target) => navigate('workshop', { item: target }))` alongside the existing `offShow` wiring (`App.jsx:78`).
15. Write tests 16-20 above.
16. Comment on #864 noting #1215's "Redirects" item is satisfied by #864's own AC/break-test; tick it there, not as a new ticket.
17. Comment on #878 to fold in A16's `sync:stuck:` half as part of its scope once Vitals exists; tick that half against #878.
18. Open a new ticket for **H11** (Project profiles → Workshop ▸ Projects), blocked by #864.
19. Open a new ticket for **H13** (Project readiness → Workshop ▸ Projects), blocked by #864.
20. Open one combined new ticket for **H12 + Health's pipeline checks** (both → "Workshop, pipeline activity"), flagged as needing a mock-up/Decisions round first (no such view exists), per #1213's 2026-11-09 decision.
21. Open a new ticket for **C6** (desktop notifications → Workshop), carrying the `c6-mechanism` Decision above.
22. Update #1215's own checklist: tick A4, C4, C7, A16's Workshop half with this PR linked; tick Redirects and A16's Vitals half with #864/#878 linked; tick H11, H13, H12/pipeline-checks, C6 with their new ticket links.