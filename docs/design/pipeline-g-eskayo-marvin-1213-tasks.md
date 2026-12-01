1. **Baseline grep pass** — run the phrase list above against all target files/tickets, record hit counts (the "red" state).
2. **Workshop plan (`review-tab-merge-2026-10-29.md`)** — amend items 1–3 ("MARVIN is on it", pipeline line addition, "What goes away"), the `machines-home` decision note, the Projects sentence, and the ticket-861 line, per §5.1 verbatim text.
3. **Vitals spec (`vitals-v5-2026-10-30.md`)** — amend refresh item 3, "What it covers", the Body-regions line (drop Pipeline), "Dead and stuck", "Answers are the approval", and the six inventory-table rows, per §5.2.
4. **CONTEXT.md** — amend "Monitored system", "Worker lifecycle on the map", "Dead and stuck", "Vitals tab layout", "Where things live", retitle+amend "Device columns on Activity" and "Chat helpers in Activity", retitle "Autonomous agents (Health)", amend "Project goals on the boards and in Activity", per §5.3.
5. **ADR 0052** — append the D3 amendment footer (Workshop ▸ Now, Auto throttle card, ticket 1041).
6. **ADR 0083** — append the decision-6 amendment footer (pipeline loops also show in the Workshop's pipeline line).
7. **ADR 0053, 0068, 0036** — append a short "stale, refreshed 2026-12-01" note on each pointing at their Workshop-side successor (ticket 862's Up next, ticket 864's Proposals view, Workshop ▸ Projects readiness respectively), per §5.4 item 3.
8. **Ticket #861** — re-title and rewrite the opening paragraph and acceptance criteria to split Workshop (helper health, running work/slots, parallel toggle) from Vitals (machine awake/asleep/load only); post a GitHub comment stating exactly what moved (required by #1213's own acceptance criteria).
9. **Ticket #878** — replace the two "Build" bullets and the tab-dot/badge/boot-verdict line per §5.5 item 2.
10. **Ticket #873** — add the pipeline-problems-aren't-in-the-column note per §5.5 item 3.
11. **Ticket #883** — change the acceptance-criterion line from "appears in Vitals under the pipeline" to "appears in the Workshop's pipeline line (and as a Stuck row)" per §5.5 item 4.
12. **Ticket #920** — add the Workshop ▸ Stuck / grey-in-Vitals line per §5.5 item 5.
13. **Ticket #864** — add the pipeline-line/helpers/dispatch-switch/readiness-chips sentence to "What to build" per §5.5 item 6.
14. **Ticket #1123** — add "and shows in the Workshop's pipeline line" to the breaker-alert bullet per §5.5 item 7.
15. **`dashboard-ux-potholes-2026-10-29.md`** — drop "Pipeline" from line 110's regions list; amend the three table rows (Pipeline results, Autonomous agents/profile toggles/ticket-agent proposals, tab dot/badge/boot verdict) per §5.6 bullet 1, resolving the stale `controls-home` tags.
16. **`docs/design/864-projects-shipped/index.html`** — amend the three INV table cells (Banner, Device columns, Chat helpers) at lines 544–546 per §5.6 bullet 2.
17. **Confirm `health-metrics-redo-2026-10-21.md` untouched** (zero-diff check) and that `WorkshopTab.jsx`/`ActivityBoard.jsx` are left alone with a one-line note in the PR explaining why (deferred to the Workshop bugs ticket).
18. **Post-edit grep pass** — re-run the phrase list; confirm zero hits outside `health-metrics-redo-2026-10-21.md`'s history text; confirm every edited anchor carries its 2026-11-09 (or 2026-12-01, for the "stale, refreshed" ADRs) date stamp.
19. **Open the PR** naming "Closes #1213", linking the grep before/after output, and noting the ticket-861 comment was posted.