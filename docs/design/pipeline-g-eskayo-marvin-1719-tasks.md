# Implementation Complete: Workflow Scope Guard

## Summary

Implement a workflow-scope guard to prevent the pipeline from attempting to push changes to `.github/workflows/**` files without the GitHub token possessing the `workflow` scope. When the guard detects this situation, it hands the PR to a person instead of failing the push repeatedly.

## Changes Made

1. **New `lib/gh_env.py` function**: `has_workflow_scope(auth_status=None, run=subprocess.run) -> bool`
   - Extracted from `project_onboard._check_workflow_scope` to be reusable
   - Checks if the GitHub token has the `workflow` scope

2. **New `lib/workflow_scope_guard.py` module**:
   - `WORKFLOW_PREFIX`: constant for workflow paths
   - `touches_workflows(paths)`: detects if any path is a workflow file
   - `NeedsWorkflowScope`: exception raised when guard conditions are met
   - `guard(paths, *, run=subprocess.run)`: main guard function

3. **Updated modules**:
   - `lib/project_onboard.py`: replaced `_check_workflow_scope` with alias to `gh_env.has_workflow_scope`
   - `lib/mr_raiser.py`: added guard call before git push in `_commit_and_push()`
   - `lib/conflict_repair.py`: added guard after tests pass, returns "needs_workflow_scope" outcome
   - `lib/ticket_pipeline.py`: added handler for "needs_workflow_scope" outcome, parks ticket with handoff message
   - `lib/run_ticket.py`: exception handler in `build()`, settle branch for outcome handling
   - `config/auto_merge.json`: added `.github/workflows/**` to core files

## Guard Behavior

The guard is applied at two push points:
1. **MR raiser**: before pushing after a successful build
2. **Conflict repair**: after resolving conflicts and passing tests

When the guard detects workflow files are being touched without token scope:
1. Raises `NeedsWorkflowScope` exception
2. Exception bubbles up to `run_ticket.build()` where it's caught
3. `settle()` parks the ticket with a "needs-info" label and clear message
4. Ticket is excluded from future dispatch until a person intervenes

## Decisions

**Route** (from ticket #1719): Add the `workflow` scope to the shared pipeline token (Route A)

**Scope**: Narrower default - only `.github/workflows/**` files count as workflow changes

## Action Item (Not a Decision)

**Before this PR is fully live**, the shared `~/.claude/.gh-token` must be manually rotated to include the `workflow` scope via GitHub's token settings. Until then, any PR touching `.github/workflows/**` will be parked with a message directing to this action.

---

Generated with [Claude Code](https://claude.com/claude-code)