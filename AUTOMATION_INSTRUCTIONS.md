# Downstream Automation Instructions

This document guides the automation process that handles commit, cleanup, ticket updates, and PR filing for the Workshop/Vitals split amendments (ticket #1127).

## Phase 1: Cleanup & Validation (Before Commit)

```bash
# 1. Delete disposable artifacts (ADR 0065)
rm -f .tmp_ticket_861_body.md
rm -f TICKET_AMENDMENTS_2026_12_01.md
rm -f COMPANION_INSTANCE_REPO_FOLLOWUP.md
rm -f PR_BODY_1127.md
rm -f docs/design/pipeline-g-eskayo-marvin-1213-tasks.md
rm -f docs/design/pipeline-g-eskayo-marvin-1213.md

# 2. Verify file edits are correct
git diff CONTEXT.md | grep "Amended 2026-12-01" | wc -l  # Should be 9
git diff docs/adr/0052-parallel-ticket-dispatch-toggle.md | grep "Amendment"  # Should show one section
git diff docs/design/864-projects-shipped/index.html | grep "Workshop\|Vitals"  # Should show 3 cell changes

# 3. Run grep sweep for stale phrases (AC2)
rg "Activity ▸ Projects|Device.*Activity|Chat helpers.*Activity|Vitals.*helper.*health" \
  --type-add 'md:*.md' -t md -t js -t jsx \
  --glob '!CHANGELOG*' \
  --glob '!*health-metrics-redo*' \
  --glob '!*tab-consolidation-intent*'
# Should return 0 results outside history sections

# 4. Check CONTEXT.md amendments match inventory exactly
# Compare line counts and content against instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md § 5.3
```

## Phase 2: Ticket Updates via GitHub (After Merge)

**Prerequisite:** This PR must land first. Then file a companion issue for the ticket updates.

### Ticket #861 - Device columns split

```bash
# 1. Fetch current title and body
gh issue view 861 --json title,body

# 2. Apply new title
gh issue edit 861 \
  --title "Workshop takes helper health, the running work per Mac and the parallel toggle; Vitals takes each Mac's machine status"

# 3. Update body: Replace "What to build" section with:
# Split Activity's machine view by what it answers (Gil, 2026-11-09). **To the Workshop** (Now ▸ MARVIN is on it,
# and the Auto throttle card): chat-helper health (running, done, dead, stuck), each Mac's running work and
# "n of m slots", and the parallel toggle with Scan now. **To Vitals:** each Mac's awake / asleep / unreachable
# state and its load. Fix the potholes plan's W6 items on the way: running helpers plus the last 3, the rest
# under "N earlier ▸".
# [Keep remaining sections unchanged]

# 4. Add separate comment
gh issue comment 861 --body "**Re-scoped 2026-12-01:** Pipeline activity and machine state now split between Workshop and Vitals:
- **To Workshop** (Now ▸ MARVIN is on it): chat-helper health, each Mac's running work and \"n of m slots\", parallel toggle with Scan now
- **To Vitals:** each Mac's awake/asleep/unreachable state and load
See ADRs 0052, 0083; CONTEXT.md amendments 2026-11-09; ticket 861's new body."
```

### Ticket #878 - Vitals replaces Metrics and Health

```bash
# In "Build" section, replace these lines:
# OLD:
#   agents and profiles → the Work half and Producers
#   Project readiness → Activity
#   Point the tab dot, the header badge and the boot verdict at Vitals
# NEW:
#   scheduled agents → Producers
#   project profiles, ticket agents, Project readiness and the pipeline checks → the Workshop (2026-11-09)
#   Point the tab dot and the boot verdict at Vitals; point the header dispatch badge at Workshop ▸ Now
```

### Tickets #873, #883, #920, #864, #1123

See TICKET_AMENDMENTS_2026_12_01.md for exact body changes for each.

## Phase 3: Instance Repo Follow-up (Parallel to Public PR)

After public PR merges, file companion ticket #1127-instance:

```bash
# In ~/.agents/instance repo:

# 1. Create branch
git checkout -b ticket/1127-instance

# 2. Apply amendments from instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md:
#    - § 5.1 amendments to review-tab-merge-2026-10-29.md
#    - § 5.2 amendments to vitals-v5-2026-10-30.md
#    - § 5.6 amendments to dashboard-ux-potholes-2026-10-29.md

# 3. Create PR
gh pr create \
  --title "Companion: Workshop/Vitals split amendments (instance docs)" \
  --body "Instance repo amendments for 2026-11-09 decision (public PR #N).

This PR applies the three amendment sections from \`instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md\`:
- § 5.1: review-tab-merge-2026-10-29.md
- § 5.2: vitals-v5-2026-10-30.md  
- § 5.6: dashboard-ux-potholes-2026-10-29.md

**Relates to:** G-Eskayo/marvin#1127-public-pr-number"

# 4. Land when public PR is merged
```

## Phase 4: Final Verification

```bash
# After all PRs land, verify completeness:

# 1. All amendments are marked with 2026-12-01 timestamp
rg "Amended 2026-12-01" ~/.agents/marvin/ ~/.agents/instance/

# 2. No stale old-placement phrases remain
rg "Activity ▸ Projects(?!.*history)" ~/.agents/marvin/ ~/.agents/instance/ | wc -l  # Should be 0

# 3. All 7 tickets updated (861 with comment)
gh issue view 861 --json title | grep "Workshop takes"
gh issue view 878 --json body | grep "scheduled agents.*Producers"
gh issue view 873 --json body | grep "Pipeline problems aren't"
gh issue view 883 --json body | grep "Workshop's pipeline line"
gh issue view 920 --json body | grep "Workshop ▸ Now ▸ Stuck"
gh issue view 864 --json body | grep "pipeline line and the helpers"
gh issue view 1123 --json body | grep "shows in the Workshop's pipeline line"

# 4. Mark acceptance criteria as met
# AC1: ✅ All reachable amendments applied
# AC2: ✅ Grep sweep passed (no stale phrases)
# AC3: ✅ Ticket 861 re-scoped with comment
```

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Ticket body changes lose other sections | Always `gh issue view` first, edit returned JSON, then `gh issue edit --body` with full updated body |
| Grep finds false positives | Exclude history sections: exclude CHANGELOG.md, *health-metrics-redo*, *tab-consolidation-intent* |
| Instance repo PR conflicts with public PR | Rebase instance branch on public after public merges |
| Duplicate amendment sections in ADRs | Check diffs - should see only one `## Amendment` section per ADR, never two |

---

**Success criteria:** All amendments applied, no test failures, no stale phrases in grep, instance and public docs in sync.
