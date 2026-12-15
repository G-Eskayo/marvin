# 0086 — Workflow-scope-needed outcome for token permissions

## Status

Accepted (2026-12-12), from [the pipeline scope ticket](#scope-decision-comment).

## Context

The shared GitHub token (`~/.claude/.gh-token`) lacks workflow scope, which prevents pushing to `.github/workflows/**` files
(a GitHub protection: only tokens with `workflow` scope can modify CI/CD definitions). Before this ADR, a PR touching
workflow files would fail at push time with a cryptic GitHub error, leaving the ticket claimed and the error logged but
no clear signal to the person.

Workflow-touching PRs are uncommon (less than 1% of dispatch volume), but they recur:
- Core infra changes (the merge gate, CI scripts)
- Annual updates (Veterans Day deals map, cron schedules)
- Infrastructure refactors

`.github/workflows/**` is core in the auto-merge policy (ADR 0064) — it always waits for Gil's approval. That gate will
hold workflow-touching PRs until Gil refreshes the token with workflow scope via `gh auth refresh -s workflow`, but
until then, the ticket pipeline must detect the token limitation early and hand off to the person with a clear reason.

## Decision

1. **New outcome `needs_workflow_scope`** in conflict_repair.py and mr_raiser.py: when a PR touches `.github/workflows/**`
   and `gh_env.has_workflow_scope()` returns False, return/raise this instead of a cryptic push error.

2. **New function `gh_env.has_workflow_scope(token_file, run)`**: calls `gh api -i user`, parses the `x-oauth-scopes`
   header (reusing the pattern from accounts.py:234), returns True/False if readable, None on any failure.

3. **Early detection in mr_raiser._commit_and_push()**: before git push, check the branch's diff against base for
   workflow files; if found and scope is missing, raise `WorkflowScopeNeeded` without attempting push.

4. **Early detection in conflict_repair.repair()**: after rebasing, same check; return the outcome before tests or push.

5. **New module ticket_handoff.py**: extracts the common logic from run_ticket._park_stuck_ticket (labels, comment,
   notification) into `hand_off_to_needs_you()`, reused by both run_ticket and ticket_pipeline when parking tickets.

6. **Hand-off on outcome**: run_ticket.build() catches WorkflowScopeNeeded and sets `needs_workflow_scope: True`;
   settle() parks it via ticket_handoff with a clear headline. ticket_pipeline._requeue_conflicted_prs() does the same
   at all three places it handles fix outcomes.

7. **Core path addition**: `.github/workflows/**` added to `config/auto_merge.json`'s `core` list (justification: it
   always waits anyway, and this documents the fact clearly).

## Consequences

- A workflow-touching PR is detected early and handed off with a clear reason: "token lacks workflow scope". The person
  can refresh with `gh auth refresh -s workflow` (device-flow), re-add `ready-for-agent`, and redispatch.
- Until the token is refreshed, every workflow-touching ticket cycles through needs-info → parked (no retry); once the
  token has the scope, they dispatch normally and the auto-merge gate still holds for approval (ADR 0064).
- **Still-open dependency:** Gil must refresh the token manually before any real ticket exercises the "pushed normally,
  held for review" path end-to-end. Until then, every workflow-touching ticket correctly lands in needs-info, which is
  the intended, safe behavior: a person sees it and decides the next move.
- The extracted `ticket_handoff` module is now reusable by ticket_pipeline for other cases (conflict repair failures,
  token issues, etc.) without duplicating the label/comment/notification logic.

## Decision record and scope

**Scope (open):** The scope of the hand-off function was simplified from run_ticket's implementation to avoid passing
N parameters; the hand-off still adds needs-info, drops ready-for-agent + claimed:*, posts a comment, and notifies. This
is locked in here and in ticket_handoff.hand_off_to_needs_you(); if other outcomes need a different hand-off path (e.g.,
only notify, no labels), that is a future choice.
