# Ticket Amendments for 2026-12-01 (Workshop/Vitals Split)

This document records the ticket amendments needed to reflect the Workshop/Vitals split decision (Gil, 2026-11-09). These should be applied via `gh issue edit` after code review approval.

## Ticket #861 - Device columns split

**New Title:**
```
Workshop takes helper health, the running work per Mac and the parallel toggle; Vitals takes each Mac's machine status
```

**Body - Replace "What to build" section with:**
```
Split Activity's machine view by what it answers (Gil, 2026-11-09). **To the Workshop** (Now ▸ MARVIN is on it, and the Auto throttle card): chat-helper health (running, done, dead, stuck), each Mac's running work and "n of m slots", and the parallel toggle with Scan now. **To Vitals:** each Mac's awake / asleep / unreachable state and its load. Fix the potholes plan's W6 items on the way: running helpers plus the last 3, the rest under "N earlier ▸".

[Rest of body unchanged - keep everything after "North-star fit"]
```

**Add separate comment:**
```
**Re-scoped 2026-12-01:** Pipeline activity and machine state now split between Workshop and Vitals:
- **To Workshop** (Now ▸ MARVIN is on it): chat-helper health, each Mac's running work and "n of m slots", parallel toggle with Scan now
- **To Vitals:** each Mac's awake/asleep/unreachable state and load
See ADRs 0052, 0083; CONTEXT.md amendments 2026-11-09; ticket 861's new body.
```

---

## Ticket #878 - Vitals replaces Metrics and Health

**Body - In "Build" section, replace these lines:**

Old:
```
- agents and profiles → the Work half and Producers
- Project readiness → Activity
- Point the tab dot, the header badge and the boot verdict at Vitals
```

New:
```
- scheduled agents → Producers
- project profiles, ticket agents, Project readiness and the pipeline checks → the Workshop (2026-11-09)
- Point the tab dot and the boot verdict at Vitals; point the header dispatch badge at Workshop ▸ Now
```

---

## Ticket #873 - Vitals tab mock-up

**Body - Add after first paragraph or in appropriate section:**
```
Pipeline problems aren't in the column (they're the Workshop's, 2026-11-09), unless decision `vitals-verdict` says otherwise.
```

---

## Ticket #883 - Pipeline purpose check

**Body - Change Acceptance Criterion:**

Old:
```
It appears in Vitals under the pipeline and nudges once
```

New:
```
It appears in the Workshop's pipeline line (and as a Stuck row), and nudges once
```

---

## Ticket #920 - Dead and stuck workers

**Body - Add:**
```
Shown in Workshop ▸ Now ▸ Stuck; a Mac that can't be reached is grey in Vitals.
```

---

## Ticket #864 - Workshop Projects, Shipped, Proposals

**Body - Add to "What to build" section:**
```
the pipeline line and the helpers in Now (from ticket 861), and on each project row its dispatch switch, Test setup and readiness chips (from Health)
```

---

## Ticket #1123 - Close the loops

**Body - On "The pipeline's failure breaker alerts when it trips" line, append:**
```
and shows in the Workshop's pipeline line
```

---

## Application Instructions

Run these commands (each ticket, after fetching current body):

```bash
gh issue edit 861 --title "Workshop takes helper health, the running work per Mac and the parallel toggle; Vitals takes each Mac's machine status"
gh issue edit 861 --body "[new body from above]"
gh issue comment 861 --body "[re-scoped comment from above]"

gh issue edit 878 --body "[updated body from above]"

gh issue edit 873 --body "[updated body from above]"

gh issue edit 883 --body "[updated body from above]"

gh issue edit 920 --body "[updated body from above]"

gh issue edit 864 --body "[updated body from above]"

gh issue edit 1123 --body "[updated body from above]"
```

**Important:** Always fetch the current body first with `gh issue view <n> --json body`, update it with the specified changes (never replace the whole body), and then apply with `gh issue edit`.
