## North-star fit

**Reuses, before adding anything new:**
- `waitForRequiredChecks` / `requiredCheckNames` (`dashboard/webhook-server/merge.js:17,974,1130`) — already called once per gated merge; the version-bump-into-PR design calls it a second time on the version-bump commit's SHA instead of inventing a new CI-wait primitive.
- The branch→push→`gh pr create` sequence already built in `auto_merge_executor.py:383-406` (`RealIO.open_revert`) — auto-sync's new PR-opening code is the same shape (fetch, worktree/branch, commit already exists, push, `gh pr create`), not a new pattern.
- The existing autonomous-merge decision pipeline (`lib/ticket_pipeline.py` → `lib/auto_merge_shadow.py` → `lib/auto_merge_executor.py:run()` → `POST /approve`) — code_sync only needs to *open or update* a PR; whether it gets merged without Gil stays entirely governed by the policy/ramp gate that already exists (`lib/auto_merge_policy.py`). Nothing in `code_sync.py` calls `/approve` itself — doing that would hand code_sync a new unilateral "approve myself" power the owner never asked for in this ticket (he asked only *how pushes reach main*, not for a new autonomous-merge path), so I did not build one.
- `inRepoQueue` (`dashboard/webhook-server/merge.js:800-802`) already serializes all `mergePr` calls per repo — this is what removes the "races another merge" risk, with no new locking needed.
- `bin/gh`'s documented `MARVIN_NO_TICKET="<reason>"` override (`docs/agents/decisions-format.md`'s sibling rule, `lib/pr_ticket_check.py:16,29`) — the one existing, intended mechanism for a ticket-less infrastructure PR; reused rather than inventing a fake ticket reference.
- `_commit_local`'s existing commit-message convention (`lib/code_sync.py:909-910`, `auto-sync (<machine>): N file(s) changed`) — reused verbatim as the new PR's title/body instead of a new format.

**Why this is the simplest sufficient approach:** both direct-push sources collapse to the same fix — stop writing to `main` directly, write to a branch instead, and let infrastructure that already exists (the gate, the auto-merge policy, the required-checks wait) do everything downstream. No new queue, no new approval path, no new config file. The one genuinely new cost is unavoidable given GitHub's own rule: a protected branch re-checks required status checks on whatever SHA is about to merge, so adding the version-bump commit costs one more `waitForRequiredChecks` wait per merge — bounded, and reusing the exact function already in the hot path.

**Where it spends/saves:** spends one extra required-checks wait per gated marvin merge (necessary, not optional, under branch protection). Saves the three-attempt non-fast-forward retry loop in `applyVersionBump` (dead weight once the branch has a single writer under `inRepoQueue`'s lock) and the whole `_push_after_merge` conflict-retry-against-`main` path for the engine repo (a PR never needs to already be fast-forward of main — the gate rebases it).

**More capable or more passive:** purely infrastructural — no user-facing behavior changes. It lets Gil turn on branch protection (#826) without losing either automated version bumps or cross-machine sync, which is what unblocks the rest of that chain. Machine: none specific — this is pipeline code, not a task that runs on one box.

## Tests to write first

**`dashboard/test/changelog.test.js` / `dashboard/test/merge.test.js`** (version bump into the PR):
1. Two sequential marvin merges (serialized by `inRepoQueue`) each bump the version correctly off the other's committed state — no missed bump, no double bump, no stale `VERSION` *(ticket: "a merge whose version bump races another merge")*.
2. `applyVersionBump` pushes to the PR's own `headRefName`, never `git push origin HEAD:main`.
3. After the version-bump commit lands on the branch, `waitForRequiredChecks` is called again on its SHA, and `gh pr merge` is not attempted until that resolves green.
4. `gh issue view` (ticket labels/title) fails inside `applyVersionBump` pre-merge → merge still proceeds without the bump, `versioning:failed` recorded (preserves "bookkeeping never blocks merge," docs/design/pipeline-g-eskayo-marvin-97.md).
5. The second `waitForRequiredChecks` call reports red/timeout on the version-bump commit → the PR is **not** merged (refused, not force-merged on stale checks).
6. Malformed `VERSION` (not `X.Y.Z`) or `CHANGELOG.md` missing its `# Changelog` heading on the PR branch → clear throw, merge proceeds bump-less, branch not left corrupted.
7. `ticketNumber === null` (manual PR, or a new auto-sync PR) → version-bump step never runs, zero extra `waitForRequiredChecks` round trip.
8. The PR branch already carries this PR's CHANGELOG entry (retried merge attempt) → `applyVersionBump` is a no-op (today's idempotency guard, now checked against the branch's own tip).
9. A transient `NOT_MERGEABLE` retry inside `mergePrUnqueued` (existing 3-attempt loop) never applies the version bump twice.
10. `ctx` truthy (clarity-captions-style PR) → versioning still never fires, no push to its `headRefName` (regression guard after the refactor).

**`lib/tests/test_code_sync_push.py`** (auto-sync opens a PR), using a fake `gh`/IO the same way `auto_merge_executor.py`'s `RealIO` is faked in its own tests, never a mocked `git`:
11. Nothing changed and HEAD already matches `origin/main` → no PR opened, no `gh` call made at all *(ticket: "a sync with nothing to sync")*.
12. Nothing changed but HEAD has unpushed commits (the existing "ahead, clean tree" branch) → those commits go onto `auto-sync/<machine>`, exactly one PR opened/updated, `main` never touched directly.
13. A commit lands on `auto-sync/<machine>` while that branch's PR is (simulated) mid-gate-rebase → the push succeeds (side-branch push, protection never applies), no second PR is created, `main`/the in-flight merge is untouched *(ticket: "an auto-sync during a merge")*.
14. Two back-to-back `push()` cycles with real changes each → second cycle finds the first cycle's open PR via `gh pr list --head <branch>` and pushes onto it instead of creating a duplicate.
15. `gh pr create` fails (network/rate-limit/refusal) → local commit preserved, logged as a push failure (`SYNC_FAILURE_RE` contract intact for Health/stuck-episode tracking), next cycle retries.
16. `gh pr list --head <branch>` returns malformed JSON → fails closed: logs and retries next cycle, never opens a duplicate PR, never drops the commit.
17. `gh pr create` is invoked with `MARVIN_NO_TICKET` set (so `bin/gh`'s `PR_NAMES_NO_TICKET` rule doesn't refuse it) and the body never fabricates a "Part of #N" reference.
18. A human pushed directly to `main` between cycles → `push()` doesn't crash reconciling that, and still routes its own pending commits through the PR path rather than falling back to a direct push.
19. `repo.name == UNION_REPO_NAME` (`~/.claude`) path is completely unchanged — still pushes directly, no `gh` call introduced (regression guard that the new logic is scoped to the engine repo only).
20. A large batch (hundreds of changed files) → PR title/body truncates the same way the existing commit message does (`to_commit[:20]`), no oversized-arg failure.

**`lib/tests/test_branch_protection.py`** (acceptance criterion, end-to-end):
21. `direct_pushes()` against a simulated history made only of PR-merge commits (no bare "Version X.Y.Z" or "auto-sync (...)" first-parent commits) returns `[]`, so `branch_protection.py apply` no longer refuses for direct pushes.

No Decisions section: the owner already answered the only open design choice on the issue ("Through PRs..."). The sub-choices below it (drop the non-fast-forward retry loop, don't let code_sync call `/approve` itself, use `MARVIN_NO_TICKET` rather than a fake ticket ref) are implementation judgment calls, made and justified above — not things that need his input.

## Task List

1. `lib/tests/test_branch_protection.py`: add test 21 (direct_pushes on a merge-only history).
2. `dashboard/test/changelog.test.js`: add tests 2, 4, 6, 8 for `applyVersionBump`'s new branch-target behavior.
3. `dashboard/webhook-server/changelog.js`: retarget `applyVersionBump` to push onto the PR's `headRefName` (worktree from `origin/<headRefName>`, idempotency check against that branch's own tip); drop the 3-attempt non-fast-forward retry loop.
4. `dashboard/test/merge.test.js`: add tests 1, 3, 5, 7, 9, 10 for the reordered merge sequence.
5. `dashboard/webhook-server/merge.js`: move the `versioning` stage to run before `stage('merging', 'started', '')`, after the gate's own `waitForRequiredChecks` (or, for an ungated merge, right before the merge attempt); on success push the bump then call `waitForRequiredChecks` again on its SHA before `gh pr merge`.
6. `lib/tests/test_code_sync_push.py`: add tests 11, 12, 19, 20 (no-PR-needed cases, union-repo regression, size).
7. `lib/code_sync.py`: add a `gh`-calling seam (fake-able IO, mirroring `auto_merge_executor.RealIO`) and `_sync_branch_name`/`_open_or_update_sync_pr` helpers; wire them into `_push`'s engine-repo branch in place of `git push origin main`, reusing `_commit_local`'s summary for the PR title/body and setting `MARVIN_NO_TICKET`.
8. `lib/tests/test_code_sync_push.py`: add tests 13, 14, 15, 16, 17, 18 (concurrency, dependency failure, ticket-rule, stale state) against the new seam.
9. `lib/code_sync.py`: remove `_push_after_merge`'s conflict-retry-against-`main` path for the engine repo (now dead — a PR branch is never force-fast-forwarded against main); keep it for `.claude`.
10. Run the full Python + dashboard suites (not just the touched files) before this becomes a PR — `lib/code_sync.py` and `dashboard/webhook-server/merge.js` are both listed `core` in `config/auto_merge.json`, so this PR will always wait for Gil's own Approve regardless.
11. Write a short ADR recording this decision (doc-first process) alongside the PR, referencing #826 and #869.