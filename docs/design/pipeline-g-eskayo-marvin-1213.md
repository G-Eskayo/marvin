## North-star fit

**Reuses:** the decision text already recorded and answered in `instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md` §5 (`vitals-verdict`, `map-work-half` — both answered by Gil 2026-11-09) and its own worked-out amendment text for every target file. This ticket does not design anything new; it transcribes already-approved amendments into the live docs/ADRs/tickets. I re-read every target file listed below (current state, 2026-12-01) and none of them has been amended yet — the drift the ticket describes is still live three weeks later.

**Simplest sufficient approach:** a line-level sweep (`Edit`) of each named section, each carrying a dated note ("Amended 2026-11-09" / "Amendment (2026-11-09)"), never a rewrite of surrounding text. ADRs get a footer amendment, not a rewrite (per the ticket's own instruction and ADR convention elsewhere in this repo, e.g. ADR 0083 §"Amends [[0017]] on format only"). This is the cheapest form that is still auditable later (anyone can find "why does this say X" by searching for the date).

**Resources:** pure doc/ticket edits, no code, no tests to run, no CI. Token cost is the read-and-rewrite of ~15 files/tickets; no runtime cost. The "grep for old phrases" acceptance check is a one-off verification pass, not a new persistent script — adding a permanent lint for prose phrasing would be over-engineering for a one-time historical sweep (Colton check: the underlying problem is "this sweep was done," not "stale phrasing must be mechanically impossible forever").

**Phone-OS / capability fit:** N/A directly — this is bookkeeping that keeps the Workshop/Vitals split (which *does* serve north star 2, "nothing breaks silently," and the OS direction) from rotting back into confusion every time someone opens an old doc or ticket. Leaves the owner (and future agents) more capable: no more bouncing between "old tab" and "new tab" mental models when picking up a ticket.

**Where it spends, not saves:** this is a 12+ file edit sweep with no shortcuts — the ticket itself says the half-applied decision is *why* things feel broken, so skipping any of §5's items reproduces the same problem. No north star argues against doing all of it; the only lever is sequencing (below).

## Current state of each target (checked 2026-12-01, before editing)

All still show the **pre-2026-11-09** text the ticket describes — confirmed by reading each file/ticket directly, not assumed from the inventory doc:

| Target | Current state |
|---|---|
| `review-tab-merge-2026-10-29.md` | item 3 and "What goes away" still say Device columns/Chat helpers → "see decision `machines-home`" (old: Vitals); decision `machines-home` still shows only the old `[x] Vitals` radio, no note |
| `vitals-v5-2026-10-30.md` | §"What it covers" still says "the work MARVIN does on a project"; refresh item 3 still says "Projects (the Work half)... as in the original v5"; inventory table still has old Health→Vitals rows |
| `CONTEXT.md` | "Monitored system" (:518), "Where things live" (:1097), "Device columns on Activity" (:1502), "Chat helpers in Activity" (:1506), "Autonomous agents (Health)" (:1101), "Project goals...in Activity" (:1521) all unamended |
| ADR 0052 | D3 still says "the control lives in the Activity tab's device strip," no amendment footer |
| ADR 0083 | decision 6 still says only "Vitals shows and fixes loops," no amendment footer |
| ADR 0053, 0068, 0036 | no "stale, refreshed" note anywhere |
| #861, #878, #873, #883, #920, #864, #1123 | bodies match the ticket's "today" quotes verbatim — none edited |
| `dashboard-ux-potholes-2026-10-29.md` | line 110 regions list still includes "Pipeline"; rows at lines 96, 101, 104 still old |
| `docs/design/864-projects-shipped/index.html` | INV table rows 544–546 still say "Vitals alarms" / "Vitals (decision machines-home)" / "Vitals helper health" |
| `health-metrics-redo-2026-10-21.md` | already marked "stays as the history" by its own superseding doc — correctly needs no edit |

**Explicitly out of scope** (confirmed by reading the issue's own "What to change" list, which omits these, and by the inventory's own wording "for whoever builds it"): `WorkshopTab.jsx:302`'s footer text and `ActivityBoard.jsx:14`'s header comment. Both still say the old thing (checked), but the issue body only lists "the Workshop footer text (fixed by the Workshop bugs ticket)" under Other files — i.e. deliberately deferred to that other ticket, not this doc sweep. I will note both as "explicitly superseded elsewhere, not touched here" to satisfy acceptance criterion 1 without scope creep.

## Tests I will write first

This ticket has no "How we'll try to break it" section and no app behavior — it edits prose, docs and ticket bodies. The adversarial-test equivalent for a pure documentation sweep is a **verification pass**, run before and after editing, built from the acceptance criteria and the misuse cases a doc sweep actually fails on:

1. **Baseline grep (run first, expect many hits):** confirm every old phrase below is currently present, so I know the "before" state is real and I'm not fixing something already fixed:
   - `"the Activity tab's device strip"` (ADR 0052)
   - `"Vitals shows and fixes loops."` with no amendment following (ADR 0083)
   - `"work MARVIN does on a project (its pipeline, agents and helpers)"` (CONTEXT.md, vitals-v5 spec)
   - `"Everything about the machinery lives in the Health tab"` (CONTEXT.md)
   - `"Device columns on Activity"` / `"Chat helpers in Activity"` as headings (CONTEXT.md)
   - `"Autonomous agents** (Health)"` (CONTEXT.md)
   - `"Health ▸ Project readiness"` without a Workshop destination (vitals-v5 table, potholes table)
   - `"Projects (the Work half):"` in vitals-v5 refresh item 3
   - old INV table cells in the 864 mock-up HTML (lines 544–546)
2. **Post-edit grep (the ticket's acceptance criterion 2):** same phrase list finds **zero** hits outside a clearly marked history section (`health-metrics-redo-2026-10-21.md`, or text explicitly inside a "Today:" quote being amended). This is the test that fails if I miss a spot — exactly "verify fails when the doc changes without a corresponding grep-clean result."
3. **Every §5 location carries a dated note.** Grep for `2026-11-09` (or `Amended 2026-11-09` / `Amendment (2026-11-09)`) landing next to each of the ~15 edited anchors — catches a case where I replace text but forget the required date-and-name stamp the acceptance criterion demands.
4. **Ticket 861's re-scope is visible, not just the body.** Acceptance criterion 1213#3 wants "a comment saying what moved" — check (after posting) that a `gh issue view 861 --comments` shows the rescope comment, not just an edited body. (Build-time check; can't verify before the comment is posted, but I'm listing it now so it isn't skipped.)
5. **Decisions-block integrity.** None of the amendment edits may touch the already-answered `<!-- marvin:decisions -->` blocks in the inventory doc or in #883/#1123 — a diff review of those blocks must show no changes, since re-asking an answered decision would violate decisions-format.md.
6. **No accidental edit inside a frozen "history" doc.** `health-metrics-redo-2026-10-21.md` must show a zero-line diff — it's explicitly marked as staying as history; touching it would be the "person's mistake" case (editing the wrong doc because its name is similar to `vitals-v5`).
7. **Malformed/boundary input to the grep check itself:** phrases that are *substrings* of correct post-edit text (e.g. "Activity" still legitimately appears in `CONTEXT.md` as a retired-tab name inside amendment notes) must not false-positive the grep — the check greps for the *old full phrase*, not single words like "Activity" or "Health," so a correct amendment note that mentions the old tab name by way of explanation doesn't trip it.

No code tests apply (no `.py`/`.js` behavior changes); `run_tests.py` / `pytest` / `vitest` are not touched by this ticket and I won't run them as a substitute for the above.

## Decisions

None needed. The inventory doc's own Decisions block (`vitals-verdict`, `map-work-half`) is already answered by Gil on 2026-11-09, and every target edit below transcribes that answer rather than introducing a new choice. I checked each ticket/doc for a conflicting newer decision and found none.

## Task List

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