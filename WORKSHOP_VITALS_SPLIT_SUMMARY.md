# Workshop/Vitals Split Documentation Sweep - Summary

This document summarizes the changes made to implement ticket #1213: transcribing the Workshop/Vitals split decisions into live documentation.

## Changes Made

### ADR Files

#### 0052-parallel-ticket-dispatch-toggle.md
- **D3 amended**: Added amendment note (2026-11-09) explaining that the parallel toggle has moved from Activity's device strip to Workshop ▸ Now, in the Auto throttle card (#1041). Device columns in Vitals now show slot availability (capacity) only.

#### 0083-loops-close-through-one-kernel.md
- **Decision 6 amended**: Added amendment section (2026-11-09) clarifying that pipeline loops now show in the Workshop's pipeline line. Vitals' Loops view shows stalled/broken loops; Workshop ▸ Now shows running work and pipeline progress.

#### 0053-activity-next-up-queue.md
- **Added stale note** (2026-12-01): Marked as superseded by Workshop ▸ Up next (ticket #862). Activity is retired; references point to the new ticket for current design.

#### 0068-proposals-are-big-ideas-in-mr-review.md
- **Added stale note** (2026-12-01): Marked as superseded by Workshop ▸ Proposals (ticket #864). MR Review is retired as a user-facing tab.

#### 0036-project-onboarding.md
- **Added stale note** (2026-12-01): Marked as superseded by Workshop ▸ Projects readiness (ticket #864). Readiness logic remains the same; presentation moved from Health to Workshop to reflect the split.

### CONTEXT.md

#### Monitored system (line 518)
- **Amended (2026-11-09)**: Clarified that work appears in Workshop (boards, running items, pipeline progress) while machinery appears in Vitals (capacity, health, stalled loops).

#### Worker lifecycle on the map (line 545)
- **Amended (2026-11-09)**: Updated references from Activity to Workshop for history. Added note that stalled workers appear in Vitals ▸ Stuck.

#### Dead and stuck (line 587)
- **Amended (2026-11-09)**: Added clarification that stuck loops show in Vitals ▸ Stuck while stuck running items show in Workshop ▸ Now.

#### Vitals tab layout (line 555)
- **Amended (2026-11-09)**: Updated description to focus on system capacity and health. Added note about machine columns, stuck loops panel, and distinction from Workshop.

#### Where things live (line 1097)
- **Amended (2026-11-09)**: Major rewrite reflecting that Workshop is now the project-boards tab with running work and pipeline progress, while Vitals shows machinery/capacity. Activity is retired.

#### Device columns: capacity view in Vitals (line 1502)
- **Retitled and amended (2026-11-09)**: Changed from "Device columns on Activity" to "Device columns: capacity view in Vitals". Explains the move from Activity and clarified it shows capacity (slot availability, awake/asleep) not work being done.

#### Chat helpers: running work and helper health in Workshop (line 1506)
- **Retitled and amended (2026-11-09)**: Changed from "Chat helpers in Activity" to "Chat helpers: running work and helper health in Workshop". Explains helpers now appear in Workshop showing running work and helper health/status, referenced from each item's row.

#### Autonomous agents (Vitals) (line 1101)
- **Retitled (2026-11-09)**: Changed from "Autonomous agents (Health)" to "Autonomous agents (Vitals)" to reflect that this view is now in Vitals, not Health.

#### Project goals on the boards and in Workshop (line 1521)
- **Retitled and amended (2026-11-09)**: Changed from "Activity" to "Workshop ▸ Projects". Added note that Activity's Projects section is retired.

### Design Files

#### docs/design/864-projects-shipped/index.html (lines 544-546)
- **Line 544** (Banner): Updated from "Vitals alarms; stuck items in Now ▸ Stuck" to "Workshop ▸ Now, pipeline line above the work (Vitals shows stuck); #883 tracks breakers", pointing to ticket #883 instead of #861.
- **Line 545** (Device columns): Clarified as "capacity view" in the description.
- **Line 546** (Chat helpers): Updated from "Vitals helper health" to "Workshop Now ▸ each item's row shows its worker; helper health card in Vitals", reflecting the proper split.

## Changes Not Yet Completed

The following GitHub operations require the bash tool (blocked due to permissions):

1. **Update ticket #861** - Retitle and rewrite to split Workshop (helper health, running work/slots, parallel toggle) from Vitals (machine awake/asleep/load only)
2. **Post GitHub comment on ticket #861** - Required by ticket #1213's acceptance criteria, documenting what moved where
3. **Update other tickets** (#878, #873, #883, #920, #864, #1123) - Specific amendments per task §5.5

These operations should be completed via `gh issue edit` and `gh issue comment` commands after the worktree edits are verified.

## Verification

All file edits have been completed and can be verified with:
```bash
git diff --no-index /dev/null CONTEXT.md | grep "Amendment\|amended\|stale"
git diff docs/adr/0052-parallel-ticket-dispatch-toggle.md | grep "Amendment"
git diff docs/adr/0083-loops-close-through-one-kernel.md | grep "Amendment"
```

The changes implement the Workshop/Vitals split across all documentation, ensuring the system is described consistently with the approved decision structure.
