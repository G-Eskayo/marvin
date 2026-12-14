## North-star fit

#1215 is a checklist umbrella (10 old-tab capabilities with no ticket). It carries no `What to build`/`How we'll try to break it` section, only `Task and purpose`, `Checklist`, `Acceptance criteria`. This is a **rebuild**, not a fresh start: PR #1595 already implemented this exact ticket, passed verification (9087/9089 tests, mutation gate pending), and was sent back only because `dashboard/test/workshop_now.test.jsx` got a same-lines conflict with main — not because the design was wrong. I re-read #1595's design doc, its code-review notes, and re-verified every file/line reference against the **current** main (which has moved: `next_step.js` gained a whole `askOrNull`/`pendingAsks`/owner-decisions machinery since, dated comments "Gil, 2026-12-02" and "Gil, 2026-12-06"). The old split still holds, with one correction:

- **A4 is narrower than the ticket states.** The ticket says Workshop rows show neither unblocks nor the ask. Checked against code: `next_step.js`'s `ticketStep`/`prStep` already surface the real ask as the row's verb (`Answer 2 decisions`, `Your task`, `Waiting on #123`) — the Dec-02 "only real asks" rule (`next_step.js:65-68`) already replaced the old filler-prone `ask` string. The only genuine gap left is **unblocks** (count + titles). I build only that, and correct the ticket's framing rather than re-deriving ask logic that already exists.
- **A16** (Workshop half): `ActivityBanner`'s `RED_CHECK_IDS`/`isRedCheck` split (`dashboard/src/components/ActivityBanner.jsx:3-15`) still only renders inside `ActivityBoard.jsx:27` — unchanged since #1595. Buildable now for the `pipeline:breaker`/`deploy:missing:` half.
- **C4**: `dashboard/src/App.jsx:170` still literally calls `navigate('health', { view: 'agents' })`. One-line fix, unchanged.
- **C7**: `ShowWindow.jsx:149-151` still has only "Open in Docs"; `show:openInDocs` round-trip lives in `dashboard/electron/main/index.js:1352-1373` (not `show.js` as #1595's doc said — corrected location) + `dashboard/electron/preload/index.js:181,195-199` + `App.jsx:78`. Confirmed `item.pr = { repo, number, ref }` (`show_window.js:238`), so "Open in Workshop" reuses `itemTarget`'s `{repo, pr}` shape (`workshop_item.js:18-26`) exactly.
- **Redirects**: still exactly #864's own AC/break-test ("every cross-link lands in the Workshop", old deep links still resolve) — no new ticket.
- **H11, H13, H12, Health's pipeline checks, C6**: still genuinely blocked. Verified: #864/#861/#878/#1213/#1214 are all still OPEN; `WorkshopTab.jsx:326-328` still redirects Projects/Shipped/Proposals to the old `activity`/`mr-review` tabs (no Workshop ▸ Projects view exists to build H11/H13 against); no Vitals component exists anywhere (`Glob **/Vitals*` → none); no "pipeline activity" destination exists in Workshop for H12/pipeline-checks; the notification-click mechanism gap C6 found (`terminal-notifier -open` has no path back into the running Electron app — confirmed, no `app.setAsDefaultProtocolClient`) is unchanged. Inventing placement/styling for any of these would repeat the exact mistake #861/#864 already warn against.

**Reused, not rebuilt**: `blocksGraph`/`transitiveUnblocks` (`dashboard/electron/main/needs_you.js:74-137`, confirmed still inline, still imported there from `./board.js`'s `dependencyRefs`/`openDependencies`, `board.js:68-81`), `NeedsYouRow`'s unblocks/ask markup (`NeedsYouList.jsx:36-49`), the `show:openInDocs` IPC round-trip as C7's template, `ActivityBanner`'s existing severity split. The only new code is a layering fix: `next_step.js` is explicitly pure/no-IPC (its own header says so) but needs the graph logic, which today only exists in `electron/main` (wrong side of the renderer/main boundary for a pure module to import) — so it moves to `dashboard/src/lib/{ticket_dependencies,unblocks}.js`, with `board.js`/`needs_you.js` becoming importers instead of owners. One real general piece built, not six features invented.

**Tokens**: spent on the layering extraction (a reusable pure module future Workshop/Vitals work can import without reaching into `electron/main`); not spent guessing UI for Workshop ▸ Projects, a cross-process notification scheme, or a "pipeline activity" view that has no approved shape yet.

**Machine**: no preference — Electron/React change, no GPU/heavy-compute step.

**Leaves the owner more capable**: closing 4 of 10 items for real, and turning the other 6 into concrete, scoped, blocked-with-a-reason tickets (plus two comments) means Gil's checklist reflects reality instead of staying a vague "to-do," and nothing gets silently guessed into existence.

## Tests to write first

No `How we'll try to break it`/Attacks section on this ticket, so these are drawn from the sibling tickets' precedent (#864/#861/#1214's own break-tests) plus the standard misuse taxonomy, scoped to the four items being built.

**A4 — unblocks on Workshop "Your move" rows**
1. A ticket with 0 real blockers → `unblocks.count === 0`, nothing rendered (matches `NeedsYouRow`'s count-0 behavior).
2. A ticket that transitively unblocks 5 others → count 5, titles capped at 3 (`transitiveUnblocks`'s existing `.slice(0, 3)`).
3. A blocker that is itself closed, held, or `NOT_PLANNED` → excluded (mirrors `blocksGraph`'s `ignored` set) — no double counting.
4. Two tickets in different repos referencing the same number → graphs built per repo, no cross-repo bleed.
5. A circular block reference (A blocks B blocks A) → BFS with `visited` terminates, doesn't loop forever.
6. A PR-type `yours` item → no unblocks attached (unblocks is ticket-only; PRs never had it in Needs You either).
7. Extracting `dependencyRefs`/`openDependencies` (from `board.js`) and `blocksGraph`/`transitiveUnblocks` (from `needs_you.js`) into `dashboard/src/lib/ticket_dependencies.js`/`unblocks.js` must not change behavior — `needs_you.test.js` (imports `blocksGraph`/`transitiveUnblocks` from `../electron/main/needs_you.js`) and `board.js`'s own callers must pass unchanged via re-exports (regression, not a new test).
8. Malformed/missing `labels`, `blockedBy`, or `body` on a ticket object → treated as "no blockers," never a thrown error.
9. `isOpen` must stay `t.state === 'OPEN'` (not `!== 'CLOSED'`) through the extraction — an explicit regression test, since #1595's code review flagged this exact drift as a real behavior change (missing/unknown state must NOT count as open).
10. 200 tickets, one repo, dense block graph → `buildNow` builds the graph once per repo and reuses it across every `yours` row (not once per row) — a perf/correctness regression test against #1595's flagged O(Y·T) re-filtering.

**A16 — alarm banner, Workshop half**
11. A `pipeline:breaker` or `deploy:missing:` red check → renders in Workshop's `WorkshopNow`, not in the soon-to-retire Activity tab.
12. A `sync:stuck:` red check → renders in **neither** tab now (waits for #878/Vitals) — must not silently leak into Workshop for lack of anywhere else to put it.
13. Zero red checks → nothing renders (today's `if (!redChecks.length) return null` holds in the new home).
14. `window.api.health.status()` rejecting → fails closed to empty, not a crash (today's `.catch(() => setRedChecks([]))` carried over).

**C4 — dispatch badge target**
15. Clicking the badge while something is running vs. idle → both navigate to `workshop`, never `health`.

**C7 — "Open in Workshop" button**
16. A shown item with `item.pr?.number` set → button appears, opens Workshop at `{repo, pr}` (reuses `itemTarget`'s validation).
17. A shown item with no `item.pr`, or `item.pr` present but no `item.pr.number` (e.g. `pr: {}`) → button does **not** appear — a direct regression test against #1595's flagged bug (handler checked `item.pr` but not `item.pr.number` while the button checked both).
18. The main window destroyed/minimized when "Open in Workshop" fires → same restore/show/focus sequence `show:openInDocs` already uses, not a silent no-op.
19. The PR named is since merged/closed → Workshop opens it read-only via `closedPr`, not a crash or blank page.
20. Rapid double-click → one navigation (one `nav.at` timestamp), not a race.

## Decisions

<!-- marvin:decisions -->
### a4-sort: Add a sort control to Workshop ▸ "Your move", or leave it fixed?
Needs You had a 4-option sort selector (unblocks / priority / oldest / project). Workshop's "Your move" is fixed-order today ("priority, then oldest wait"). Adding a selector is new styling on an already-approved view (same caution #861/#864 apply to new placement).
- [ ] A: Add a small `<select>` next to the section's aside text, reusing `NeedsYouList`'s existing sort options and `sortRows`/`readSortPreference`/`writeSortPreference` (`needs_you_view.js`) as-is
- [ ] B: Keep the fixed order; ship only the unblocks text now

### c6-mechanism: How should a desktop-notification click reach the Workshop?
Today's click (`terminal-notifier -open <url>`) opens whatever the OS hands that URL to — no path back into the running Electron app. Fixing this is its own ticket (not this PR); the answer scopes that ticket before it's written.
- [ ] A: Register a custom URL scheme (`app.setAsDefaultProtocolClient`, macOS `open-url`) so `-open dash-item://...` focuses the app directly
- [ ] B: Point `-open` at a local callback through the existing dashboard-webhook server (reuses the `/mr-ready` port) that focuses the window and sends the IPC
- [ ] C: Leave desktop-click-to-GitHub as is for now; defer until #958 (MARVIN Mobile push) lands

## Task List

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