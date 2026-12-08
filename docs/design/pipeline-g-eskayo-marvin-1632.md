## North-star fit

**Reuses, before adding anything new:**
- `ApproveDenyActions` (`dashboard/src/components/MrReview.jsx:223`) — the exact component `PrCard` (`MrReview.jsx:521,576-577`) and the Workshop item page (`WorkshopItem.jsx:197`) already use. The code comment at `MrReview.jsx:199-200` records Gil's own reuse rule ("one implementation, not a second copy that could drift") — this ticket is that rule applied to the Now row.
- The stop-propagation wrapper (`MrReview.jsx:576`, `<div onClick={(e) => e.stopPropagation()}>`) so the click that hits Approve/Deny never also opens the row.
- The clickable-card pattern (`MrReview.jsx:532-542`: `role="button"`, `tabIndex={0}`, `onKeyDown` for Enter/Space) — Workshop's `Row` (`WorkshopTab.jsx:203-226`) is currently a real `<button>`, and a `<button>` can never legally contain another `<button>` (breaks keyboard semantics, and is what the ticket's own "focused row still opens with Enter" criterion is already solving in `PrCard`). `Row` needs to switch to the same div/`role="button"` shape `PrCard` already uses — not a new pattern.
- `feed.reload` (`useWorkshopNow`'s `load`, `WorkshopTab.jsx:17-60`, already threaded into `WorkshopTab`/`WorkshopNow` as `feed`) as the refresh hook for `onApproved`/`onDenied` — the same role `reload`/`reloadAndReturnToList` play in `MrReview.jsx:742-761` and `WorkshopItem.jsx:197`.
- The source-text assertion test style from `merge_progress_view.test.jsx:99-107` (reads the component's own source and asserts on it) for guarantees `renderToStaticMarkup` can't prove by itself (stopPropagation present, no nested `<button>`). This codebase deliberately tests React with `react-dom/server` only — no jsdom/testing-library (`vitest.config.js` comment) — so I follow that, not introduce a new test dependency.

**Not reused/rebuilt:** grouping, helper chip, evidence table, seen-marking and merge motion (sweep/away-note/chip) are explicitly #1503's scope, confirmed by #1503's own "Decided" comment (2026-12-07): *"Inline Approve/Deny on PR rows is filed separately as carry-over 5... which builds on these rows."* #1503 itself is **not merged** (draft PR #1616, 2 unresolved must-fix findings, now conflicting with main) — but checking what #1632 actually touches, the dependency is soft, not hard: `ApproveDenyActions` reads the same raw PR object Workshop's `item.pr` already carries (`next_step.js:264`, same `window.api.mr.list()` as `MrReview`), and merge motion is driven by `onApproved`'s reload, not by anything inside the row itself. So #1632 can be built now, independently, against current `main`'s single-row shape, and will compose with #1503 later (small rebase at worst) rather than being blocked on it landing first. "A PR in a collapsed project group" (one of the ticket's own break-it cases) literally cannot be exercised until #1503's collapse mechanism exists — flagged below as deferred, not skipped.

**Simplest sufficient approach:** no new component, hook, IPC call, or state machine — insert the already-built `ApproveDenyActions` into the existing row, change `Row`'s wrapper element type so that's legal HTML, wire the two existing callbacks to the feed's existing `reload`. Diff is concentrated in `WorkshopTab.jsx` + its test file.

**Resource cost:** near-zero new runtime weight (no new deps); one extra `ApproveDenyActions` mount per visible PR row, each with its own `mergeState` read + `onMergeEvent` subscription — the same per-row cost `MrReview`'s own list already pays at a similar or larger scale, so no new scaling risk. Spends a little iteration time getting the 860px wrap right (one screenshot, per the standing "Gil views mockups narrow on the Mini — check <900px" rule).

**Phone-OS / capability:** doesn't move the OS-direction needle by itself, but is "one place for the work" (north star 2/3) — Gil approves/denies from Workshop without a tab switch. Pure friction removal on a judgment he keeps making himself (still his click, still his Deny reason) — more capable, not more passive.

**Machine:** builds in this ticket's own worktree (`claimed:mac-mini` label), consistent with #1503/#1506's sibling tickets.

## Tests (written first)

From the ticket's "How we will try to break it":
1. **Approve, then click the row immediately** — clicking Approve must not also fire `onOpen` (stopPropagation holds); a second, separate click on the row after Approve opens the item page already showing the in-flight/approved state (free via `ApproveDenyActions`' own mount-time `mergeState` read, keyed by `headRefOid` — same mechanism already covered by `MrReview`'s tests, exercised here only through the new entry point).
2. **Approve on a PR GitHub just closed** — reuse-only: assert `handleApprove`'s existing `catch` → `status: 'error'` path is what renders, not a second error path invented in `Row`. One render test with a PR row headed toward `merge_ops.js`'s "closed on GitHub while merging" shape confirms the inline message shows, not a silent no-op.
3. **A PR in a collapsed project group (after #1503)** — **deferred**: no collapse mechanism exists in Workshop's Now list yet on `main` (confirmed by reading current `WorkshopTab.jsx`). Not testable now; will be covered by #1503's own collapse tests once that grouping lands, since collapse already un-renders children (same `!collapsed && children` pattern `Section` uses today) and needs no new awareness from this ticket's buttons.
4. **Two PRs for one ticket** — render two Now rows for two PRs sharing one `ticketRef`; assert each row's Approve calls `window.api.mr.approve` with its own PR's `number`/`url`/`headRefOid`, never the other's.

From "Done when" / the task description:
5. **Same states as a Review card** — proven by identity, not re-implementation: assert `WorkshopTab.jsx`'s source imports `ApproveDenyActions` from `MrReview.jsx` and does not define its own approve/deny markup or status strings.
6. **Deny leaves "Your move"** — after a simulated `onDenied`, `feed.reload()` is called (assert the prop wiring); combined with the existing `buildNow`/`prStep` tests (a non-open PR is excluded from Now), the row correctly disappears without new Now-list logic.
7. **Ticket rows unaffected** — a `type: 'ticket'` row renders no `ApproveDenyActions` and its click still calls `onOpen`; extends the existing `workshop_now.test.jsx` snapshot tests.
8. **860px: buttons wrap under the title, never over it** — extend the existing "860 px: rows stack below lg" test (`workshop_now.test.jsx:206-212`) to also assert the actions wrapper carries a forced-wrap class at narrow widths (mirroring `PrCard`'s `flex flex-wrap` + `basis-80` title block), plus a manual screenshot check at 860px (per the standing Mini-narrow-view rule) since Tailwind class assertions alone don't prove visual non-overlap.
9. **Keyboard reachability** — source-text assertion that `Row`'s outer element uses the same `role="button"`/`tabIndex={0}`/`onKeyDown` (Enter/Space → `onOpen`) shape as `PrCard` (`MrReview.jsx:532-542`), and that it is a `<div>`, not a `<button>` — a real `<button>` could not legally contain the Approve/Deny `<button>`s and would make Tab order undefined. No jsdom in this repo to simulate real key dispatch, so this follows the codebase's own precedent for such guarantees (`merge_progress_view.test.jsx:99-107`).
10. **Existing "now-row" test updates** — the current 860px test's regex (`/<button[^>]*data-testid="now-row".../`) must be updated for the new `<div role="button">` shape; same for any other test asserting `Row` renders a literal `<button>`.

Standard misuse checks beyond the ticket's own list:
11. **Malformed PR object** (missing `checks`, `headRefOid`, `canMerge`) on a Now row — must not throw; one render test with a sparse `pr` fixture, matching the style of `next_step.test`'s existing "malformed inputs never throw" tests.
12. **200-PR Now list** — extend the existing "0 items and 200 items" test to confirm every PR row (and only PR rows) gets its own `ApproveDenyActions`, none duplicated, render doesn't throw.
13. **`window.api.mr.approve`/`deny` rejecting** (IPC/network failure) — reuse-only: assert `Row`/`WorkshopNow` add no second try/catch around these calls (so `ApproveDenyActions`' own error handling, already tested in `MrReview`'s suite, can't silently diverge for Workshop).
14. **Double-click / repeat Approve** — reuse-only: no new test needed; `view.approve === 'disabled'` while `status !== 'idle'` already covers this inside `ApproveDenyActions`, unmodified.
15. **Wrong permissions** (`pr.canMerge === false`, another project's PR not wired for `merge_from_dashboard`) — one explicit render test: a Now PR row for such a PR shows "Review on GitHub ↗", not Approve/Deny buttons. Worth testing explicitly even though the logic is pure reuse, because Workshop is the first surface that can show *any* project's PR in this list (MR Review already exercises this branch, but Workshop's Now hadn't rendered a PR row with live actions before).

## Decisions

None needed. The one real sequencing question (build now vs. wait for #1503) has an unambiguous default — proceed independently, since nothing in this ticket's scope actually depends on #1503's unmerged code paths — so there's no two-sided choice to hand the owner.

## Task List

1. In `WorkshopTab.jsx`, change `Row`'s outer element from `<button onClick={...}>` to a `<div role="button" tabIndex={0} onClick={...} onKeyDown={...}>` (mirroring `PrCard`, `MrReview.jsx:532-542`), preserving all existing classes/data-attributes (`data-testid="now-row"`, `data-section`, `data-key`).
2. Import `ApproveDenyActions` from `./MrReview.jsx` into `WorkshopTab.jsx`.
3. In `Row`, for `item.type === 'pr'`, render `<div onClick={(e) => e.stopPropagation()}><ApproveDenyActions pr={item.pr} onApproved={onApproved} onDenied={onDenied} /></div>` alongside the existing title/meta content; nothing renders for ticket/proposal rows.
4. Thread `onApproved`/`onDenied` props down from `WorkshopNow` → `Row` (both calling `feed.reload`, via a prop passed from `WorkshopTab`/`WorkshopNow`'s existing `feed` object), matching `WorkshopItem.jsx:197`'s wiring.
5. Adjust the row's layout classes so the action buttons force-wrap onto their own line below the title at narrow widths (below the `lg` breakpoint) and sit inline at `lg`+, following `PrCard`'s `flex flex-wrap` + `basis-80` title-block pattern.
6. Update `workshop_now.test.jsx`'s existing 860px test (and any other test matching a literal `<button ... data-testid="now-row">`) for the new `<div role="button">` shape.
7. Add the new tests listed above (1, 2, 4-13, 15) to `workshop_now.test.jsx`, reusing existing fixtures (`pr()`, `snapshot()`) and the source-text-assertion style from `merge_progress_view.test.jsx` for keyboard/stopPropagation guarantees.
8. Run the full pytest + vitest suites (not just the touched files) before marking ready, per the standing "full suites before a hand-merge" rule.
9. Take a screenshot of Workshop ▸ Now at 860px with at least one PR row showing Approve/Deny, to visually confirm the wrap (Dev Environment Evidence), and attach via `marvin-show`.
10. Note in the PR description that grouping/collapse-reachability (break-it case 3) is deferred to #1503 and why, so it isn't silently dropped.