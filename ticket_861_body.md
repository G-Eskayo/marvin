## What to build

Split the dashboard view: **Workshop** (the new tab) will show helper health (running / stopped unexpectedly), running work and slots; **Vitals** will show only machine capacity (awake/asleep/load, per-Mac columns). The parallel-dispatch toggle moves to Workshop's Auto throttle card (#1041). The per-Mac device columns in Vitals show slot availability for capacity planning only, not the work being done.

This split reflects the user's move: Workshop answers "what is the work and who is doing it," while Vitals answers "is the system able to work" (capacity, not activity).

The look follows Vitals' and Workshop's approved designs; this ticket must not invent placement or styling. If the design doesn't say where these sit, post a mock-up with a Decisions section before building.

## North-star fit

Reuses the existing DeviceColumns, ChatHelpers and ParallelToggle components; it moves them rather than rebuilding them, distributing each to its proper home. Fixes the potholes plan's W6 items (crashed helper cards stacking forever) on the way: Workshop shows running helpers plus the last 3, the rest under "N earlier ▸".

## How we'll try to break it

- A Mac unreachable or asleep (the closed MacBook): shown in Vitals as asleep/unreachable with "as of", not a red alarm.
- 60 crashed helper cards in Workshop: no unbounded list.
- Toggle flipped while a dispatch is starting; toggled from both Macs at once.
- Vitals and Workshop not yet built on a machine: panels must still be reachable (no dead end during migration).

## Acceptance criteria

- [ ] Helper health and running work appear in Workshop; device columns (capacity view) appear in Vitals; both are gone from Activity.
- [ ] Parallel toggle moved to Workshop's Auto throttle card (#1041).
- [ ] Screenshots at about 860 px and 1440 px on the PR.
- [ ] No behaviour change to dispatch itself.

## Blocked by

None - can start immediately (place per Workshop and Vitals' approved designs; ask in a Decisions section if the design is silent)

## Docs

- ADR 0052 (D3 amended: control now in Workshop ▸ Now, ticket 1041)
- CONTEXT.md ("Device columns on Activity", "Chat helpers in Activity", "Vitals tab layout")
- Plan: `marvin-instance` docs/plans/review-tab-merge-2026-10-29.md (owner answered its Decisions 2026-10-29/30).
