# Workflow Scope Guard: Prevent Unauthorized Workflow File Pushes

## Summary

Add a comprehensive guard system to prevent the pipeline from pushing commits that modify `.github/workflows/` files when the GitHub token lacks the `workflow` scope. This prevents failures at the merge gate (`bin/gh`) and instead provides early feedback to the user, allowing them to add the required scope and retry.

**Route/Scope Decisions:**
- **Route A (recommended):** Token owner rotates `~/.claude/.gh-token` to add `workflow` scope; pipeline automatically retries on the next dispatch cycle.
- **Route B:** Token owner manually triggers redispatch after updating the token scope.

## Implementation Details

### New Module: `lib/workflow_scope_guard.py`
- `WORKFLOW_PREFIX = ".github/workflows/"`
- `touches_workflows(paths)` → list[str]: filters paths that touch workflow files (case-insensitive)
- `NeedsWorkflowScope` exception: raised when guard detects a workflow-file push without scope
- `guard(paths, *, run=...)` → None: returns immediately if no workflows touched; raises if workflows touched and scope missing

### Integration Points

1. **`lib/gh_env.py`**: Added `has_workflow_scope(auth_status=None, run=run)` public function
   - Parses `gh auth status` output to check for `workflow` scope
   - Tolerates indented/prefixed lines from different `gh` versions
   - Catches exceptions and returns False for safe "unknown" cases

2. **`lib/project_onboard.py`**: Replaced local `_check_workflow_scope()` with reference to `gh_env.has_workflow_scope`

3. **`lib/mr_raiser.py`**: Checks workflow scope before push
   - Computes changed paths: `git diff --name-only origin/main HEAD`
   - Calls `workflow_scope_guard.guard(changed, run=gh_env.run)`
   - Raises `NeedsWorkflowScope` if detected; propagates to `run_ticket.py`

4. **`lib/conflict_repair.py`**: Checks workflow scope when repairing conflicts
   - After computing `changed` paths (line 288), guards before tests
   - Returns `{"outcome": "needs_workflow_scope", "files": [...], "reason": str(exc)}`
   - Prevents wasted test run when scope is missing

5. **`lib/ticket_pipeline.py`**: Handles `needs_workflow_scope` outcome in `_requeue_conflicted_prs()`
   - Added `_hand_off_needs_workflow_scope()` helper (follows `needs-reengagement` pattern)
   - Removes all `claimed:*` labels and adds `needs-reengagement`
   - Posts comment with `HANDOFF_MARKER` explaining scope requirement and files
   - Applies at three points: review-findings PR, sent-back PR retry, new PR

6. **`lib/run_ticket.py`**: Handles `NeedsWorkflowScope` exception in `build()`
   - Added `except workflow_scope_guard.NeedsWorkflowScope` → sets `outcome["needs_workflow_scope"] = True`
   - Added `settle()` branch: parks ticket to person with explanation
   - Added to `BREAKER_EXEMPT` with reason
   - Added to `build_only_line()` keep tuple for box-build VM boundary

7. **`lib/box_build.py`**: Pass through flag
   - Added `"needs_workflow_scope"` to clean tuple in `classify()`

8. **`config/auto_merge.json`**: Workflow files moved to core
   - Added `".github/workflows/**"` to core list (waits for Gil, never auto-merges)

### Test Coverage

**New tests in `lib/tests/test_workflow_scope_guard.py` (9 tests, all passing):**
- Empty path list, non-workflow paths, matching paths (case-insensitive)
- Guard returns immediately for non-workflow paths
- Guard raises when scope missing; returns when scope present
- Indented scope line handling
- Exception contains matched paths

**New tests in `lib/tests/test_gh_env.py` (6 tests, all passing):**
- Parsing with/without workflow scope
- Indented scope line tolerance
- Empty/no-scopes-line cases
- Quoted and spaced scope names

**Updated `lib/tests/test_run_ticket.py`:**
- Exemptions test now expects `{env_missing, too_vague, needs_workflow_scope}`

## User-Facing Behavior

1. **Happy path (scope present):** Pipeline pushes normally, no change
2. **Workflow files touched, scope missing:**
   - Conflict repair returns early with `needs_workflow_scope` outcome
   - `mr_raiser._commit_and_push()` raises before push
   - Ticket is parked with handoff comment
   - Owner sees: "GitHub token lacks 'workflow' scope; add it to ~/.claude/.gh-token and retry"
3. **After scope is added:** Ticket redispatches; pipeline succeeds

## Action Note (not a Decision)

The `~/.claude/.gh-token` file still requires manual rotation by the owner to add the `workflow` scope before Route A becomes fully live. GitHub's web UI or `gh auth refresh` can update the token; the new token replaces the old one in `~/.claude/.gh-token`, and the pipeline automatically retries on the next dispatch cycle.

## Files Changed

- `lib/gh_env.py`: +28 lines (new public function)
- `lib/project_onboard.py`: ~20 lines (import + replacement)
- **`lib/workflow_scope_guard.py`**: +49 lines (new module)
- `lib/mr_raiser.py`: +5 lines (import + guard call)
- `lib/conflict_repair.py`: +4 lines (import + guard call)
- `lib/ticket_pipeline.py`: +50 lines (helper + 3 outcome handlers)
- `lib/run_ticket.py`: +20 lines (import + exception handler + settle branch + BREAKER_EXEMPT + build_only_line)
- `lib/box_build.py`: +1 line (flag in clean tuple)
- `config/auto_merge.json`: +1 line (workflow files in core)
- `lib/tests/test_workflow_scope_guard.py`: +90 lines (new test file)
- `lib/tests/test_gh_env.py`: +28 lines (6 new tests)
- `lib/tests/test_run_ticket.py`: +1 line (test name update)

**Net: +273 lines code + tests, fully tested**

---

🤖 Generated with [Claude Code](https://claude.com/claude-code)
