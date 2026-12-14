# ADR 0088: Version Bump Before Merge (Not After)

**Date:** 2026-12-13  
**Status:** Decided  
**Related Issues:** #826, #869

## Problem

Currently, version bumps are applied *after* a merge lands on main (the post-merge phase). This creates several issues:

1. **Late feedback**: if the version bump fails (push rejected, merge conflict with concurrent changes), the PR has already merged. The fix must be applied to main afterward, not to the PR.
2. **Retest after version**: the bumped commit on main should be tested before it reaches any consumer, but today nothing re-checks after the version lands.
3. **Branch-agnostic versioning**: version bumps currently target main unconditionally, even when the merge is from a feature branch. This breaks the merge-to-feature-branch use case (#869).

## Solution

Move version bumping to run *before* the merge:

1. After the gate passes and all required checks pass (gate + CI both green), apply the version bump.
2. Push the bumped commit onto the PR's `headRefName` (the actual merge source branch), not main.
3. Only after that succeeds, merge the PR (which now contains the version bump).
4. The bump is idempotency-checked against the target branch's own tip, not main.

### Stage Timeline (Before → After)

**Before (old order):**
- gate:started → gate:passed → merging:started → merging:passed → versioning:started → versioning:passed → rebuilding:started → done:passed

**After (new order):**
- gate:started → gate:passed → versioning:started → versioning:passed → merging:started → merging:passed → rebuilding:started → done:passed

## Implementation Details

### `dashboard/webhook-server/changelog.js`

The `applyVersionBump` function now accepts an optional `headRefName` parameter:

```javascript
applyVersionBump({ ticketNumber, prUrl, headRefName }, exec, repoPath)
```

- If `headRefName` is provided, the version bump fetches and targets that branch (`origin/${headRefName}`) instead of `main`.
- Idempotency checks are run against the target branch's tip, not main.
- After computing the bump, the commit is pushed to `origin/${headRefName}`.

### `dashboard/webhook-server/merge.js`

Version bumping now runs before the merge attempt:

1. After the gate passes and `waitForRequiredChecks` succeeds, check if a ticket is linked (`!ctx && ticketNumber !== null`).
2. If yes, stage `versioning:started`, call `applyVersionBump({ ticketNumber, prUrl, headRefName }, exec, REPO_PATH)`.
3. If the version bump succeeds, stage `versioning:passed`. If it fails, stage `versioning:failed` and throw (never reach merge).
4. Only after versioning passes, proceed to `stage('merging', 'started', '')`.

### Edge Cases

- **No ticket linked**: skip versioning entirely (no stage recorded). Merge proceeds directly.
- **Versioning fails**: the PR is NOT merged. The failure is recorded on the ticket timeline. The PR stays open for fixing.
- **Concurrent bumps**: each retried push goes onto the PR's branch, so the idempotency check and merge-base logic work correctly even if another run tries to bump the same PR.

## Benefits

1. **Earlier feedback**: if versioning fails, the PR never merges. No cleanup on main needed.
2. **Testable**: the version-bumped commit on the branch is re-tested before merge (via CI wait after gate).
3. **Branch-agnostic**: works correctly for merging onto feature branches, not just main.
4. **Atomic**: versioning and merge are ordered; both succeed or the PR stays open.

## Risks & Mitigations

**Risk:** Version bump takes significant time, increasing merge latency.  
**Mitigation:** The version bump is a small git operation (write 2 files, commit, push). Typical time is <5s. The gate is the time bottleneck, not versioning.

**Risk:** A race where the same PR is approved twice, trying to version twice.  
**Mitigation:** The idempotency check detects the PR URL in CHANGELOG and returns early. The push to the branch still fails (non-fast-forward), retried, and succeeds after fetching the remote's new tip.

## Backward Compatibility

This change is **not backward compatible** in the sense that the merge stage timeline changes (versioning moves earlier). However:

- The PR merge itself is unaffected; it still lands on the target branch.
- Stage recording logic is updated to record the new order.
- Scripts that depend on the stage timeline must be aware of the new order.

## Tests

New tests added to verify:

- `changelog.test.js` tests 2, 4, 6, 8: verify branch-target behavior (`headRefName` parameter).
- `merge.test.js`: updated stage timeline test to expect the new order.
- `test_branch_protection.py` test 21: merge-only history edge case.

## References

- #826 (merge-time gate implementation, sets stage for this change)
- #869 (merge-to-feature-branch use case that requires version-on-branch)
- Original decision: versioning after merge was chosen for simplicity when version bumping was first wired into the merge flow. This ADR corrects that in light of new use cases and learnings.
