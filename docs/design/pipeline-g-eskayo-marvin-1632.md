## North-star fit

**Reuses before adding anything new:**
- `ApproveDenyActions` (`dashboard/src/components/MrReview.jsx:223`) — the exact component, unmodified. Already reused twice: by `PrCard` (`MrReview.jsx:577`) for MR Review's own cards, and by `WorkshopItem.jsx:197` for the PR detail page inside Workshop itself (`onApproved={reload}`, `onDenied={() => { reload(); onBack?.() }}`). This ticket is the third call site, not a new implementation — exactly the "one implementation, can't drift" the ticket asks for.
- The clickable-row-with-an-escape-hatch-control pattern: `role="button" tabIndex={0}` + `onClick`/`onKeyDown` on the row, and a nested interactive element with its own `onClick={(e) => e.stopPropagation()}` — reused verbatim from `PrCard` (`MrReview.jsx:532-538, 576`) and from `ProjectBoard.jsx`'s PR chip (`ProjectBoard.jsx:36-45`), the established way this codebase lets a sub-control act without opening the row underneath it.
- `feed.reload` — already returned by `useWorkshopNow()` (`WorkshopTab.jsx:59`, `return { ...state, now, reload: load }`) and already re-triggered by the merge webhook's existing `mr:refresh` trigger. No new plumbing is needed for a row to update or leave its section once GitHub confirms — `WorkshopItem.jsx:197` already proves this wiring for the same component.

**Why this is the simplest sufficient approach:** the only new code is `Row`'s branch for `item.type === 'pr'` — swap its wrapper from `<button>` to `<div role="button">` (so a real nested `<button>` is valid HTML) and drop in `ApproveDenyActions` with `onApproved`/`onDenied` both calling `feed.reload`. No new component, no new state machine, no schema change, no backend/webhook change.

**Where it spends (deliberately, flagged below):** Workshop ▸ Now has no project grouping/collapse and no merge-motion sweep today — not on `main`, and not even in #1503's own draft PR (G-Eskayo/marvin#1616), which only adds the helper chip, evidence-verdict glyph and seen-marking (confirmed by reading its diff: `groupItems` is added to `mr_groups.js` but never called from `WorkshopTab.jsx`, and `MergeMotion.jsx` is never imported there). Two of #1632's four break-tests ("collapsed project group" and the "merge motion from #1503" done-when line) assume features that don't exist yet anywhere. Building them now would mean forward-porting #1503's undelivered scope inside this PR — bigger and riskier than "Approve/Deny on a row" asks for. See Decision `dep1503`.

**Leaves the user more capable:** yes — removes a page round-trip for the single most common action (approve/deny), which is exactly what north star 3 asks for ("fewer steps for the owner"). Runs on whichever machine renders the dashboard (frontend-only change); no new machine/process involved.

## Decisions
<!-- marvin:decisions -->
### dep1503: #1503's grouping/collapse and merge motion aren't built yet (its own draft PR #1616 doesn't add them, and is stuck in draft with 2 must-fix findings + a conflict with main). How should #1632 proceed?
- [ ] A: Ship now against today's flat Now-view rows (no project-group collapse, no animated merge-motion sweep). A merged/denied row still updates correctly via the existing `feed.reload()` trigger — just without the sweep animation. Revisit the sweep once #1503 actually lands.
- [ ] B: Hold #1632 until #1503's PR #1616 is finished (must-fix findings fixed, rebased) **and** actually adds grouping/collapse + merge motion to Workshop Now, which it doesn't yet even as a draft.
- [ ] C: Finish the missing pieces of #1503 (wire `groupItems`, collapse, and `MergeMotion.jsx`'s `useMergeMotion`/`MotionSlot` into `WorkshopTab.jsx`) inside this same PR, then layer Approve/Deny on top, closing both tickets together.

<!-- /marvin:decisions -->

Recommendation if a default is needed: **A** — cheapest, delivers the actually-requested feature (inline approve/deny) without taking on #1503's unfinished, currently-blocked work; the two affected break-tests become "not yet applicable" and get picked up with #1503.

## Tests (written first)

Automated, in `dashboard/test/workshop_now.test.jsx` (extends its existing `renderToStaticMarkup`-only convention — this repo has no jsdom/event-simulation environment for dashboard tests, confirmed in `vitest.config.js`: `"Tests render React components to static HTML (react-dom/server)"`; behavioral/visual checks below are listed separately as manual):

1. A PR row (`item.type === 'pr'`, `pr.canMerge !== false`) renders a `role="button" tabIndex="0"` container — never a `<button>` — containing real `<button>` elements for Approve/Deny.
2. A ticket row (no PR) still renders exactly as today: `<button data-testid="now-row">`, with no Approve/Deny markup anywhere — "ticket rows with no PR still open the item page" (done-when).
3. A PR row with `pr.canMerge === false` renders ApproveDenyActions' own "Review on GitHub ↗" read-only branch, no Approve/Deny buttons — confirms the row wires the real `pr` object through end-to-end (wrong-permissions misuse case).
4. Two Now items wrapping two different PRs (same `ticketRef`, e.g. #50 and #999) each render their own PR's number inside their own action block — "two PRs for one ticket: each row's buttons act on its own PR."
5. Across every section (stuck/yours/marvin/next/waiting), the rendered Now view never contains a `<button>` nested inside another `<button>` — guards the invalid-HTML/double-activation defect class the wrapper-swap exists to avoid.
6. A malformed feed item — `item.type === 'pr'` but `item.pr` is `null`/`undefined` (stale cache, partial read) — renders without throwing, falling back to a plain non-interactive row (bad/malformed-input misuse case, not named in the ticket's own list).
7. 300 PR rows spread across sections render without error (reuses this file's existing "200 items" / #1503's "300 items" scale convention) — repeats/scale misuse case.

Manual, via the `run` skill in a real browser before marking this done (named explicitly because the vitest harness cannot execute click/keydown handlers — this is a pre-existing limit of the whole dashboard test suite, not one this ticket introduces):

- M1. Approve a row, then immediately click the row background: the item page opens showing the in-flight/approved state; no second Approve fires.
- M2. Approve a row whose PR GitHub closes moments later: the inline correction state (already built into `ApproveDenyActions`) shows on the row — not a silent no-op.
- M3. At 860 px, the Approve/Deny buttons sit on their own line under the title, never beside or over it.
- M4. Tab reaches Approve then Deny in document order after the row; Enter activates whichever is focused (a button, or the row itself when nothing inside it has focus).
- M5. Deny opens the same modal as MR Review; once denied, the row leaves Your move on the next reload.

## Task List

1. Decide `dep1503` (owner) — determines whether step 2 touches only `WorkshopTab.jsx`/`MrReview.jsx` (option A) or also `mr_groups.js`/`MergeMotion.jsx` (option C).
2. In `WorkshopTab.jsx`, add a `reload` prop/callback threaded from `WorkshopNow`'s `feed.reload` down through `rows()`/`Row` (mirroring how `onOpen` is already threaded).
3. In `WorkshopTab.jsx`'s `Row` function: for `item.type === 'pr' && item.pr`, swap the outer `<button>` for a `<div role="button" tabIndex={0} onClick={() => onOpen(item)} onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && onOpen(item)}>` (same className, plus `cursor-pointer`); keep the plain `<button>` for every other row type unchanged.
4. Import `ApproveDenyActions` from `./MrReview.jsx` into `WorkshopTab.jsx`; render it inside the PR row's title block, below title/meta/strip, wrapped in `<div onClick={(e) => e.stopPropagation()}>`, with `onApproved={reload}` and `onDenied={reload}`.
5. Write the automated tests (T1–T7 above) in `dashboard/test/workshop_now.test.jsx`, reusing its existing `pr()`/`ticket()`/`snapshot()` fixtures.
6. Run the full pytest + vitest suite (not a subset — per the "full suites before a hand-merge" rule) and fix anything it surfaces.
7. Manual verification via the `run` skill: M1–M5 above, including the 860 px check.
8. Open the PR naming `Closes #1632`, carrying the Decisions section's recorded answer (or, if A was already assumed as default per this plan, state that explicitly and let the PR's own Decisions re-ask if the owner wants a different option).