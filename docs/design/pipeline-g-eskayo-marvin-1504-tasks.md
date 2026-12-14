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