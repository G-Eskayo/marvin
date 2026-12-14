## North-star fit

Reuses, before adding anything: `MrDetail.jsx`'s `LinkedIssue` (export, line 107) and its Docs→/Board→/Jump-to-Decisions JSX block (lines 244–263) for the new item-page links; `projectIdOf` (`src/lib/projects.js`) for the Docs→ target; `WorkshopItem.jsx`'s own `useRead` helper (line 127, the same pattern already powering `ticketRead`/`closedRead`/`eventsRead`) for the new parent-PRD fetch; `WorkshopItem.jsx`'s own `Card` component for the new section; `App.jsx`'s existing `onOpenBoard={(repo) => navigate('activity', { repo })}` pattern (lines 179/183) for the new Board→ handler, built inside `WorkshopTab` from the `navigate` prop it already receives — no new prop threading through `App.jsx`. `useScrollPlace`'s existing `'workshop-item'` segment (`WorkshopItem.jsx:153`) plus the base-level key already give Now its own saved scroll place (`createScrollArea`'s `placeKey`, `src/lib/scroll_places.js:16`) — verified by reading that code; this ticket adds a test for it, not new production code. `scroll_places.test.js`'s "wiring" static-scan test (lines 185–199) is the pattern reused for the new nav-deep-link regression test.

Simplest sufficient approach: everything the ticket asks for already has an identical, working twin in `MrDetail.jsx`/`MrReview.jsx`/`App.jsx`; the work is wiring the same three links and one fetch into `WorkshopItem.jsx`, plus tests. No new abstraction, no new component, one new small test file.

Token/resource cost: spends a small, fixed amount (one more IPC read per item page, already paid by `MrDetail` for the same data) to save a much larger ongoing cost — Gil no longer has to leave the Workshop item page to read a PRD, reach the project board, or jump to Decisions, which is exactly what #1289's "two tabs, neither complete" problem costs today.

Leaves the user more capable: this is pure plumbing-of-navigation, not automation of judgment — it puts the same controls he already uses in one place, nothing is now done *for* him that he could learn from doing himself.

## Decisions

None. Every piece here reuses an existing, already-decided pattern (MrDetail's three links, the existing `onOpenBoard` wiring style, the existing scroll-place engine); there is no design choice left for the owner to make.

## Tests (written first)

From "How we'll try to break it" plus the PRD comment's edge cases:

1. **Call-site enumeration ("lands somewhere real").** New `dashboard/test/nav_deep_links.test.jsx`: statically scan `src/**/*.jsx` for `navigate('mr-review', ...)` / `navigate('activity', ...)` call sites (mirroring `scroll_places.test.js:188-198`'s regex-scan style, since neither `MrReview` nor `ActivityBoard` is rendered as a full component in any existing test — confirmed by search — so a full-mount test would be new, heavy infrastructure this ticket doesn't need). Assert the exact enumerated set of 7 call sites (`App.jsx:179,183,191`; `WorkshopTab.jsx:326,327,328,334`) is unchanged, and for each, grep the destination component's source for the matching nav-consuming code (`ActivityBoard.jsx`'s `nav.repo` check, `MrReview.jsx`'s `props.nav?.view` check) so a call site whose destination stopped reading its field fails loudly.
2. **A ticket with no parent.** `WorkshopItem` with `initial.context = { parent: null }`: the new "Design & Architecture (parent PRD)" card renders `LinkedIssue`'s "Not available." text, not a crash or blank card.
3. **A parent that is closed.** `WorkshopItem` with `initial.context = { parent: { number, title: '…', body: '…', state: 'CLOSED', updatedAt } }`: the card renders the parent's body without error (matches `MrDetail`'s `LinkedIssue`, which has no closed-state branch today — confirmed by reading it).
4. **Docs→ / Board→ / Jump-to-Decisions presence and absence.** `onOpenDocs`/`onOpenBoard` passed → buttons present and call `onOpenDocs(projectIdOf(repo))` / `onOpenBoard(repo)`; omitted → buttons don't render (no crash). Decisions present (PR-led or ticket-led) → jump button present, `scrollIntoView` target id matches `DECISIONS_ANCHOR`; no decisions, or a read-only/merged PR → no jump button (mirrors `mr_detail_look_first.test.jsx:253-267`).
5. **A PR with no ticket.** (Existing case, re-asserted): the new parent-PRD card does not render at all (`ticketNumber == null`), same gating as today's `item-ticket` card.
6. **Back returns to the same scroll place on Now.** New test using `createScrollArea` directly (`src/lib/scroll_places.js`) with the exact segment lifecycle `WorkshopTab`/`WorkshopItem` produce: no `'workshop-item'` segment while Now is shown (base-only key) → scroll to X; set `'workshop-item'` to an item key (open item) → scroll to Y; remove the segment (Back) → assert `scrollTop` restores to X. Proves the existing engine really does what the ticket requires, without needing a full React-mount harness this codebase doesn't otherwise use.
7. **Misuse not in the ticket's own list:** malformed/huge ticket body in the parent (already covered generically by `IssueBodyView`, exercised here only to confirm `LinkedIssue` doesn't duplicate that work); `api.mr.ticketContext` rejecting (network/API failure) → card shows "Failed to load: …", same as `ticketRead`'s existing error path, not a crash; calling `onOpenBoard`/`onOpenDocs` repeatedly (double-click) → each call is a plain, idempotent `navigate()`, no state corruption (already true of the reused pattern, asserted once).

## Task List

1. `WorkshopItem.jsx`: import `LinkedIssue` from `MrDetail.jsx` and `projectIdOf` from `../lib/projects.js`; add `onOpenBoard` to the component's props.
2. `WorkshopItem.jsx`: add a `contextRead = useRead(...)` call (same pattern as `ticketRead`) fetching `api.mr.ticketContext(ticketNumber, repo)`, gated on `ticketNumber != null`.
3. `WorkshopItem.jsx`: add the Docs→ / Board→ / Jump-to-Decisions buttons paragraph next to `item-meta`, gated on `onOpenDocs`/`onOpenBoard`/`decisions` respectively, reusing `MrDetail.jsx`'s exact button JSX/styling.
4. `WorkshopItem.jsx`: add the "Design & Architecture (parent PRD)" `Card`, gated on `ticketNumber != null`, rendering `LinkedIssue` from `contextRead`, placed after `TicketCard`.
5. `WorkshopTab.jsx`: pass `onOpenBoard={(repo) => navigate('activity', { repo })}` into `<WorkshopItem>` (reusing `App.jsx`'s existing pattern, built from the `navigate` prop `WorkshopTab` already has).
6. Write test 1 (new `dashboard/test/nav_deep_links.test.jsx`, call-site enumeration).
7. Extend `dashboard/test/workshop_item.test.jsx` with tests 2–5 (parent PRD: missing/closed/error, Docs→/Board→/Jump buttons, no-ticket gating).
8. Extend `dashboard/test/workshop_item.test.jsx` (or `scroll_places.test.js`) with test 6 (scroll-place lifecycle via `createScrollArea`).
9. Run the dashboard test suite in full (not just the touched files — per the full-suites-before-hand-merge rule) and confirm green before opening the PR.
10. In the PR description, note the #1214-item-5 overlap resolution (parent PRD and Docs→ are now done here, so #1214 should drop those two sub-bullets, keeping only the "GitHub disagreed" notice item) for whoever closes that ticket out next.