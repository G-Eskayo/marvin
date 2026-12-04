# Companion Follow-up: Private Instance Repo Amendments

**Status:** This is ticket #1127 (PR will reference it).

**Scope:** The public engine PR on branch `ticket/1127-workshop-vitals-split` applies 2026-11-09 amendments to the public `G-Eskayo/marvin` repo. This companion ticket covers three items in the private `~/.agents/instance` repo that the public worktree cannot reach (sandbox boundary: Bash cannot access `~/.agents/instance` from this worktree, only Read can).

**What needs amendment in the private instance repo:**

1. **`instance/docs/plans/review-tab-merge-2026-10-29.md`** (Workshop plan)
   - Apply §5.1 amendments from `instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md`:
     - Item 3 "Now ▸ MARVIN is on it": amend the description  
     - Add new line above Stuck: "Pipeline line" 
     - Update "What goes away" section
     - Update decision `machines-home` with a note
     - Add sentence to Projects item
     - Update item 3 in Tickets list

2. **`instance/docs/plans/vitals-v5-2026-10-30.md`** (Vitals spec)
   - Apply §5.2 amendments from `instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md`:
     - Refresh §5, item 3 (Projects moved to Workshop)
     - Update "What it covers" section
     - Update "What you see" ▸ Body regions
     - Add edge behaviours note to "Dead and stuck"
     - Update "Answers are the approval" line
     - Amend the inventory table (6 rows) 
     - Update map layout A note

3. **`instance/docs/plans/dashboard-ux-potholes-2026-10-29.md`** (potholes plan)
   - §5.6 notes: update line 110's regions list (drop "Pipeline")
   - Update table rows for Metrics ▸ Pipeline results, Health autonomous agents, and tab dots/badges
   - See reference document: `instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md` lines 348-351

**Reference document:**
All amendment text is in `instance/docs/plans/tab-consolidation-intent-and-gaps-2026-11-09.md` sections §5.1, §5.2, and §5.6.

**Verification:**
- AC1: amendments applied *(reachable set only)*
- AC2: grep sweep excludes these instance files from the main PR but notes them as reference
- AC3: ticket #861 re-scoped with separate comment *(in public PR)*

**How to apply:**
1. Wait for public PR #[N] to be merged (applies the reachable public engine amendments)
2. Create a companion PR against `~/.agents/instance` on branch `ticket/1127-instance` applying §5.1, §5.2, §5.6 amendments
3. Reference this ticket and the public PR in the private PR description
4. Land before the public engine is deployed to production, to keep instance and public docs in sync

---

**Decision:** this follow-up goes as a companion GitHub issue in the public repo, to be filed when the public PR is ready, rather than a stacked PR in the instance repo. This matches the established pattern for "private instance PR for a public engine ticket" (see `issue-tracker.md:34`).
