## North-star fit

**Reuses before adding anything new:**
- The merge gate's existing per-repo serialization (`mergePr` → `inRepoQueue`, `dashboard/webhook-server/merge.js:800-801`) already prevents two PRs on the same repo from merging concurrently — this is exactly the race-prevention the version bump needs, so no new locking is written.
- The gate's existing rebase-then-push machinery (`rebaseAndRetest`, `merge.js:588-682`) already produces a scratch worktree rebased onto `origin/main`, retests it, and force-pushes it back onto the PR branch with a captured `sha` that `waitForRequiredChecks` waits on. The version bump becomes one more write into that same worktree before that existing push, instead of a second, separate push mechanism.
- `changelog.js`'s pure helpers (`bumpType`, `bumpVersion`, `formatChangelogEntry`) are kept as-is; only the worktree/push/retry scaffolding around them (which exists solely because the old code pushed straight to `main`) is removed.
- `lib/code_sync.py`'s own guard/lease/stuck-episode/logging machinery (`_guard_refusal`, `_leased_files`, `_files_with_conflict_markers`, `_stuck_from_previous_run`, `_log`, the stuck-episode tracker) is reused unchanged, just re-pointed at a branch instead of `main`.
- The `/approve` HTTP endpoint and its already-plumbed-but-unused `by: "auto"` path (`index.js:332,358`) is reused rather than inventing a new self-merge mechanism.

**Simplest sufficient approach:** fold the version bump into the gate's existing scratch-worktree-and-push step (one extra write + commit before a push that already happens) rather than building a second push pipeline; for auto-sync, swap one `git push origin main` for "push to a per-machine branch + `gh pr create`" and let the existing, already-tested merge gate do everything downstream — no new merge logic.

**Where it spends/saves:** spends a bit more compute per marvin-ticket merge (the gate now always runs its rebase+retest, not only when "behind and overlapping main", since a pending version bump makes a PR behind main on `VERSION`/`CHANGELOG.md` on almost every merge anyway — this is already the common case given merge velocity, so the marginal cost is small). It saves a real gap today: the version-bump commit currently ships to `main` *after* CI has already passed, so CI has never actually run on the commit that ends up on `main`. Folding it pre-merge means `waitForRequiredChecks` finally checks the real final commit — a correctness fix that falls out of the branch-protection fix for free (compounding leverage).

**More capable or more passive:** both changes keep Gil out of routine version-bump/sync mechanics entirely (no new manual step for him) while turning silent direct-push accidents into something a protected `main` and CI can see and verify — more reliable automation, not more passive ownership.

**Scope correction:** the issue's "Problem" section names `lib/code_sync.py` generally, but branch protection and `direct_pushes()` (`lib/branch_protection.py:55-62`) only apply to `G-Eskayo/marvin`'s GitHub `main`. `code_sync.py`'s *other* repo, `~/.claude` (remote: a self-hosted bare repo over Tailscale/SSH, not GitHub — see its own docstring), is unaffected by branch protection and is explicitly **out of scope**: its direct push-to-main stays as-is.

## Decisions
<!-- marvin:decisions -->
### sync-self-approve: Once code_sync.py opens a PR for an `~/.agents` auto-sync, how should it get merged?
- [ ] Self-approve: code_sync.py calls the local webhook's `/approve` with `by: "auto"` right after opening/updating the PR, so sync stays as silent as today's direct push, just routed through the real gate and CI (Recommended — matches the ticket's "the gate merges" wording and reuses the already-plumbed `by: "auto"` path)
- [ ] Leave it for a manual Approve click in the dashboard, same as any other PR — Gil sees and clicks through every sync PR (more visibility, more routine clicks)

## Tests (written first)

**"A merge whose version bump races another merge"**
- Two queued `mergePr()` calls on the marvin repo, each with a different ticket: the second PR's bump is computed from the version the first just landed (sequential `X+1`, `X+2`), proving `inRepoQueue`'s existing serialization covers the new step — not a new lock.
- The version-bump write happens inside the gate's rebased scratch worktree, so a conflicting `VERSION`/`CHANGELOG.md` from a merge that landed in between is picked up by the rebase, not raced against.

**"An auto-sync during a merge"**
- `code_sync.py push()` on `~/.agents` while another process holds that repo's `_run_lock`: the sync's branch push/PR-open must not touch `main` directly and must not deadlock with the gate's own `inRepoQueue`.
- Grep-level regression test: nothing in the new `push()` path for `~/.agents`-style (GitHub) repos calls `git push ... main` any more.

**"A sync with nothing to sync"**
- `push()` with a clean tree and nothing to push: no branch, no `gh pr create`, no `/approve` call — same no-op as today.

**Standard misuse, applied to both halves:**
- *Bad/malformed input:* `gh issue view` returns a title with a newline, or a non-3-part `VERSION`, or `CHANGELOG.md` missing its `# Changelog` heading — each existing guard (`formatChangelogEntry`, `bumpVersion`, the heading check) still throws, and now that throw must fail the *gate* cleanly (PR stays open, nothing partially committed) rather than crash after merge.
- *Empty input:* ticket has no labels (`bumpType(undefined)` → `patch`, already covered) still works when invoked from the new pre-merge call site.
- *Huge input:* a very large `CHANGELOG.md` (thousands of entries) — the heading-insert logic is O(1) on the heading position, not O(size); add a fixture-sized test to confirm no accidental full-file rewrite semantics changed.
- *Each dependency failing:* `gh issue view` fails (network/rate-limit/deleted ticket) at the pre-merge bump step → gate fails, classified `GATE_INFRA` (via `failure.js`'s `GATE_INFRA`/`summarizeGateFailure`, extended to recognize this reason) so the ticket is **not** sent back for rework and the PR is retried, not reengaged. `gh pr create` fails (rate limit/network) during auto-sync → logged via the existing `SYNC_FAILURE_RE`/stuck-episode path, run does not crash, branch is left for the next cycle to retry. The local `/approve` POST fails (webhook not running) → same logging, PR is left open rather than lost.
- *Repeats:* running `push()` twice with new changes each time reuses the same per-machine branch/PR (`gh pr list --head`) instead of opening a second PR; a version-bump gate retry (after a transient CI blip) does not double-insert the same CHANGELOG entry (existing idempotency check, now checked against the scratch worktree's own state).
- *Concurrency:* two machines (different `machine_label()`) pushing `~/.agents` around the same time get two distinctly-named branches/PRs, never force-pushing over each other; both merge independently through the existing per-repo queue.
- *Wrong permissions / stale state:* `_not_on_main`/`_skip_off_main` and `_stuck_from_previous_run` still run and still refuse *before* any branch/PR logic, unchanged.
- *A person's mistakes:* a stale local sync branch that was already merged and deleted upstream — next `push()` detects it's gone/merged and starts a fresh branch rather than resurrecting old history onto a dead PR. Conflict markers already present in a changed file still block the commit (existing `_files_with_conflict_markers` check), now scoped to the branch instead of `main`.
- *Non-marvin repos:* a `ctx` (other project) PR must never get a version-bump step at all — regression guard that the new "always gate when a bump is pending" rule stays scoped to `!ctx && ticketNumber !== null`.

## Task List

1. [ ] `dashboard/webhook-server/changelog.js`: refactor `applyVersionBump` to operate on an **already-checked-out** worktree path (no `mkdtemp`/`git worktree add`/push/retry-on-non-fast-forward of its own) — just compute the bump, write `VERSION`/`CHANGELOG.md`, `git add` + `git commit` there. Keep `bumpType`, `bumpVersion`, `formatChangelogEntry` unchanged.
2. [ ] `dashboard/webhook-server/merge.js`: add an optional hook to `rebaseAndRetest` (e.g. `beforePush(scratchDir)`), called after tests pass and before the `sha`/push, so the commit that gets pushed, CI-checked and merged is the version-bumped one.
3. [ ] `dashboard/webhook-server/merge.js`: in `mergePrUnqueued`, force the gate to run whenever `!ctx && ticketNumber !== null` (a pending version bump always needs the rebase+retest path), and pass the refactored `applyVersionBump` as that `beforePush` hook.
4. [ ] `dashboard/webhook-server/merge.js`: delete the current post-merge version-bump block (`!ctx && ticketNumber !== null` after `gh pr merge`) and its `VERSION_BUMP_FAILED` handling — it's now done pre-merge.
5. [ ] `dashboard/webhook-server/failure.js`: classify a version-bump-step failure as `GATE_INFRA` (word the thrown reason to match, or extend the regex) so it retries rather than sending the PR's ticket back for rework.
6. [ ] `lib/code_sync.py`: in `_push`, for GitHub-remote repos (`~/.agents`), replace the final `git push origin main` / merge-and-retry path with: push the local commit to a stable per-machine branch (`auto-sync/<machine_label()>`), via `_guard_refusal` scoped to that branch; `gh pr list --head` to find and reuse an already-open PR, else `gh pr create`. Leave the `~/.claude` (self-hosted remote) path untouched.
7. [ ] `lib/code_sync.py`: implement the chosen `sync-self-approve` option from the Decisions section.
8. [ ] `lib/code_sync.py`: remove the now-dead "already-committed-but-unpushed-to-main"/"CONFLICT merging remote while pushing pre-existing commits" branches for the GitHub-remote path; keep them for `~/.claude`.
9. [ ] Update `lib/code_sync.py`'s module docstring with the new PR-based behavior for GitHub-remote repos.
10. [ ] Write the tests above first: extend `dashboard/test/changelog.test.js` and `dashboard/test/merge.test.js` (JS), and `lib/tests/test_code_sync_push.py` (or a new `lib/tests/test_code_sync_sync_pr.py`) plus `lib/tests/test_branch_protection.py` (Python) — before each corresponding implementation step.
11. [ ] Verify AC2 live: once both changes have run clean for the `direct_pushes()` lookback window, confirm `lib/branch_protection.py apply G-Eskayo/marvin` no longer refuses for the direct-push reason (this is a real-world waiting period, not something this PR can force).