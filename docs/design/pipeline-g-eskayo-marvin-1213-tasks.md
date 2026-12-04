1. **CONTEXT.md** — apply all 9 edits from §5.3, each with `*(Amended 2026-12-01: ... — Gil, 2026-11-09.)*`:
   - Monitored system (line ~518): "work MARVIN does on a project" → "the machines MARVIN's work runs on" + Workshop note.
   - Worker lifecycle (line ~545): "(its history is in Activity)" → "(its history is on the Workshop item page)".
   - Dead and stuck (line ~588): add "Shown in Workshop ▸ Now ▸ Stuck."
   - Vitals tab layout (line ~555): add pipeline-is-Workshop's note + settle the "still open" column-placement line (settled 2026-11-04, over the map, on the left).
   - "Where things live" (line ~1097): replace the whole paragraph with the §5.3.5 text.
   - "Device columns on Activity" (line ~1502): retitle, add split note.
   - "Chat helpers in Activity" (line ~1506): retitle, replace the Activity-lists-them sentence.
   - "Autonomous agents (Health)" → "(Vitals ▸ Producers)" (locate exact heading/line).
   - "Project goals on the boards and in Activity" (line ~1521): retitle heading, and fix the now-stale "Activity ▸ Projects" row wording inside the same section (line ~1527) so AC2's grep is actually clean.
2. **ADR 0052** (`D3`, line 110): append `## Amendment (2026-12-01)` note per §5.4.1.
3. **ADR 0083** (decision 6, line 39): append amendment note per §5.4.2.
4. **ADR 0053, 0068, 0036**: append refresh/amendment notes per §5.4.3 (Activity's Next up → Workshop ▸ Up next; Proposals → Workshop ▸ Proposals; Project readiness panel → Workshop ▸ Projects).
5. **Ticket 861**: new title + new first paragraph (§5.5.1), plus a separate comment stating what moved where (AC3's second requirement).
6. **Ticket 878**: replace the two bullet lines and the tab-dot/badge/boot-verdict line (§5.5.2).
7. **Ticket 873**: add the settled-decision note (write it as settled, not conditional, since `vitals-verdict` is already answered).
8. **Ticket 883**: change the AC line "It appears in Vitals under the pipeline..." → Workshop wording (§5.5.4).
9. **Ticket 920**: add the Workshop ▸ Stuck / grey-in-Vitals note (§5.5.5).
10. **Ticket 864**: add the pipeline-line/helpers/dispatch-switch sentence to "What to build" (§5.5.6).
11. **Ticket 1123**: append "and shows in the Workshop's pipeline line" to the breaker bullet (§5.5.7).
12. **`docs/design/864-projects-shipped/index.html`**: amend the 3 INV-table destination cells (banner, device columns, chat helpers) per §5.6.
13. **Grep sweep**: run the AC2 grep across every file touched (and the rest of the public repo) for old placement phrases outside history sections; fix any remaining hits.
14. **File the companion follow-up** (ticket or PR note) covering the private-instance-repo portion (§5.1, §5.2, potholes plan) that this worktree cannot reach, and reference it from this PR's description.
15. **PR body**: name every §5 location touched, explicitly list the 3 instance-repo locations as out of scope for this PR with the reason, and close AC1 for the reachable set / AC3 for ticket 861.