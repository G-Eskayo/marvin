# ADR 0086: Finishing Tier and WIP Cap

**Date:** 2026-12-03  
**Status:** Accepted  
**Ticket:** #1546

## Problem

The ticket pipeline's dispatch order treats all ready-for-agent tickets equally, dispatching by priority and age. But tickets already invested in (with open review results, sent back for rework, or pending findings review) should be prioritized to completion before new work starts. Without a cap on work-in-progress, the queue can fill with incomplete work, stalling pipeline progress.

## Decision

1. **Finishing tier:** Tickets are categorized by investment stage:
   - `review-findings`: Work is complete, review findings pending, with an open branch to review
   - `needs-reengagement`: Sent back for rework after a failed build
   - `findings-pending`: Findings submitted, PR still in draft state

   Only `review-findings` requires an open branch; the others are finishing work at any stage. These are ordered before all other work at the same priority (ADR 0054, bug ordering, remains a separate tier).

2. **WIP cap:** A hard limit on how many finishing tickets can be in progress at once (default 5). Once exceeded, only exempt tickets are dispatched:
   - Main-red (blocks every merge)
   - Owner-decisions (merge queue waits on them)
   - Bugs (ADR 0054 tier)
   - Finishing tickets (already exempt by virtue of being finishing)

3. **Ordering:** The sort key is now:
   ```
   (not main-red, not owner-decisions, not finishing, rank, not labelled, not is_bug, -score, createdAt, number)
   ```
   Finishing tickets at the same priority and bug tier as new work now sort ahead of new work.

4. **Pre-dispatch check (ADR 0086 amendment):** Before dispatching a stale ticket (not updated in 30+ days), check whether its spec has become superseded by another open ticket. A superseded verdict hands the ticket to a person; a stale spec that isn't superseded is treated as still valid (proceeds to dispatch). This prevents building work whose goal is already covered elsewhere.

5. **Labels:**
   - `findings-pending` (new): Added when a ticket is parked with findings. Removed when a normal (non-draft) PR is raised from review.
   - `review-findings` (existing): Works as before; finishing tier recognizes it only while there's an open branch.
   - `needs-reengagement` (existing): Works as before; finishing tier recognizes it always.

## Implementation

### New Functions
- `ticket_policy.finishing_kind(issue, has_open_branch) -> str | None`: Determines which finishing tier a ticket is in.
- `spec_recheck.is_stale(ticket, now, days=30) -> bool`: Checks if a ticket's spec hasn't been updated in N days.
- `spec_recheck.check(ticket, candidates, judge=_default_judge) -> dict | None`: Calls a Judge (Haiku, no tools) to determine if a ticket is superseded.

### Modified Functions
- `ticket_policy._park_stuck_ticket()` and `run_ticket._park_stuck_ticket()`: Add `findings-pending` label when parked with findings.
- `mr_raiser._default_comment_on_ticket()`: Remove `findings-pending` label when raising a normal (non-draft) PR.
- `ticket_pipeline._unclaimed_ready_tickets()`: Compute WIP count, stamp `_finishing` on each ticket, apply WIP cap filter.
- `ticket_pipeline._order_key()`: Reorder to put finishing tickets ahead of new work at the same priority.
- `ticket_pipeline._dispatch_one()`: After retry backoff check, run spec_recheck for stale tickets; on supersede verdict, hand to person.
- `ticket_pipeline._scan()`: Handle `"superseded"` outcome same as `"backoff"` (pop and continue).
- `dispatch_concurrency`: Add `wip_cap` to DEFAULTS (default 5) and validation.

### Configuration
- `config/dispatch.json`: New optional field `wip_cap` (whole number, 1–8, default 5). Merge-on-set semantics apply.

## Rationale

**Finishing work first:** Tickets already invested in carry sunk costs. Restarting them on the current main (sent-back) or clearing findings (review-findings) completes that investment faster than starting new work and deferring their completion. Finishing work is the natural continuation of a ticket's lifecycle.

**WIP cap:** An unbounded queue of in-progress work compounds complexity and delays feedback. The cap ensures the pipeline makes progress on what's already started before taking on new commitments. Main-red, owner-decisions, and bugs are exempt because they represent either blocks (main-red) or critical path work (decisions, bugs). Finishing tickets are inherently exempt: they are already in progress and moving toward completion.

**Stale spec check:** A spec not touched in 30 days may be superceded by overlapping work, newer priorities, or external changes. The check is opt-in (only for stale tickets) and advisory (a Judge recommendation to a person, not automatic). This catches forgotten tickets before dispatching work on a spec that's no longer the goal.

**Label semantics:**
- `findings-pending`: Used by the dashboard and dispatch to signal "this ticket is waiting for a person to review findings" (a person-facing state, like `needs-info`). The label is added by run_ticket when parking with findings, and removed by mr_raiser when a normal PR is raised.
- `review-findings`: An agent-readable label (set by ticket_agents or manually) meaning "findings are on the ticket, branch exists to review them". The finishing tier only recognizes it if there's an open branch (evidence-based, not label-alone).

## Testing

- `test_ticket_policy.py`: `finishing_kind()` tests for all label combos and `has_open_branch` variations.
- `test_dispatch_concurrency.py`: `wip_cap` validation (whole number 1–8, default 5).
- `test_ticket_pipeline.py`: Ordering with finishing tier, WIP cap filtering, exemptions for bugs/owner-decisions/main-red.
- `test_spec_recheck.py`: Staleness check, judge protocol, supersede/proceed verdicts, failure modes (all fail open).
- `test_ticket_queue.py`: Regression test that `_finishing` field doesn't break dashboard queue building.

## Tracking

- Ticket #1546
- Related: ADR 0047 (deadline handling), ADR 0054 (bug tier), ADR 0052 (parallel dispatch)
