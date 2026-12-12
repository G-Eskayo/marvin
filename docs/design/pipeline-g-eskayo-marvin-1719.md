## North-star fit

**Reuses before adding anything new:**
- `lib/project_onboard.py::_check_workflow_scope` (lines 835–853) already parses `gh auth status` for the `workflow` scope — this is the exact "can the active token push workflow files" check the ticket needs. I'll promote it to a public `gh_env.has_workflow_scope()` (gh_env.py is already "the environment for a gh call" module) and make `project_onboard._check_workflow_scope` an alias, so there is one canonical implementation instead of two.
- `lib/test_change_rule.py::changes_in(worktree, base)` (already used by `sandbox_orchestration._with_real_change`) is the existing "what does this branch's diff touch, vs. the base" primitive — reused instead of writing a new git-diff wrapper.
- `lib/conflict_repair.py::repair()` already computes the exact `changed` file list right before its own push (line 245) — the new guard hooks straight into that, no new diff logic there.
- `lib/run_ticket.py`'s existing outcome-flag pattern (`env_missing`, `too_vague`, `TestTimedOut`, …: a dedicated exception → a flag in `outcome` → a dedicated branch in `settle()` → `_park_stuck_ticket`) is reused verbatim for a new `needs_workflow_scope` flag, including its existing `needs-info` hand-off (which is what already keeps a parked ticket out of `_unclaimed_ready_tickets` and `_requeue_conflicted_prs` on every later scan — no new "don't re-dispatch" mechanism is needed, the label *is* the mechanism).
- `lib/auto_merge_policy.py::area()` already treats any path in `config/auto_merge.json`'s `"core"` list as "always ask" — adding `.github/workflows/**` there satisfies "never auto-merged" with no code change, reusing the exact same matcher that already handles `**/`-style globs.
- `accounts.py::_github_live` is left untouched — it already surfaces "no workflow scope" for the Health tab via a different (HTTP-header) path for a different purpose (display, not blocking); not a duplicate worth merging.

**Simplest sufficient approach:** two push sites exist in the whole pipeline (`mr_raiser._commit_and_push`, `conflict_repair.repair`); both already compute the exact diff about to be pushed. A single pure guard function, called at both, is the whole mechanism — no new polling, no new state file, no new label scheme. I'm deliberately **not** adding a third, independent "predict the diff before the agent has written any code" check: there's no diff to inspect before the first build runs, so inventing a heuristic (ticket text matching, say) would be guesswork dressed up as detection. The "stopped before the build" language in the ticket is satisfied for every dispatch *after* the first one: once a ticket is labelled `needs-info` by this guard, the existing `ready-for-agent`/`needs_person` filters in both `_unclaimed_ready_tickets` and `_requeue_conflicted_prs` already keep it out of future dispatch — "before dispatch" is this existing filter doing its job on the label this ticket adds, not new diff-prediction code. I'm flagging this explicitly as the judgment call it is, rather than guessing silently.

**Resource cost:** adds one pure function module (no I/O beyond a `gh auth status` call that already runs on every build via `_default_fit_check`-adjacent paths) and one JSON line; no new background job, no new polling.

**Capability:** this makes failures legible (`NEEDS_WORKFLOW_SCOPE` instead of a bare git error) and stops silent retries — it doesn't automate anything a person was doing; it removes a confusing failure mode for both Gil and the agent that re-designed around it in #1658.

## Decisions carried into the PR

The ticket already has a `<!-- marvin:decisions -->` block with `route` answered by Gil's comment (**A**). The implementation plan below is built for route A. The `scope` question is still open (optional) — it only affects what gets added to `config/auto_merge.json`'s `core` list, **not** the scope-detection logic itself (GitHub's `workflow`-scope restriction is objectively just `.github/workflows/`; no judgment call there). I'll ship with the narrower default (`.github/workflows/**` only) and carry `scope` forward unanswered for Gil's button:

```markdown
## Decisions
<!-- marvin:decisions -->
### route: How should tickets that change workflow files get built?
- [x] A: Add the `workflow` scope to the shared pipeline token. Every PR that touches `.github/workflows/` is held for owner review (never auto-merged), so an agent can't quietly weaken the checks that judge it.
- [ ] B: The pipeline never pushes workflow changes. Such tickets are labelled at triage and wait in "Your move" for an interactive session to build them.
- [ ] C: A second token with `workflow` scope, used only to push branches whose diff touches workflows. The PR is held for owner review, as in A.

### scope: Which checks count as "touching CI" for the review hold? (optional)
- [ ] Only `.github/workflows/`
- [ ] Also `.github/` scripts the workflows run (`run-check.sh`, `ci-machine.sh`, `apt-install.sh`, `required-checks.json`)
```

**Operational note (not code):** route A also requires Gil to actually rotate `~/.claude/.gh-token` to include the `workflow` scope — that's a real credential change an agent can't make unattended. I'll surface this as a to-do in the PR description, not attempt it.

## Tests to write first

1. `test_touches_workflows_detects_a_new_file_not_just_an_edit` — a path list with status `A` for `.github/workflows/new.yml` is still caught (no reliance on git status).
2. `test_touches_workflows_rejects_near_miss_paths` — `.github/workflows-backup/x`, `.github/workflowsx/y`, `github/workflows/x` (no leading dot) are **not** matched; exact-prefix boundary, a person's typo/rename shouldn't false-positive.
3. `test_touches_workflows_is_case_insensitive_like_macos` — `.GitHub/Workflows/x.YML` matches, consistent with `auto_merge_policy`'s own case-insensitivity rule.
4. `test_touches_workflows_handles_bad_input` — `None`, `[]`, a list containing `None`/non-str entries, a 10k-path list: no crash, no false positives.
5. `test_has_workflow_scope_reused_unchanged_behavior` — the 5 existing `test_project_onboard.py` scope-parsing tests (`parses_yes`, `parses_no`, `single_quotes`, `empty_status`, `unparseable_status`) still pass unmodified against `po._check_workflow_scope`, now an alias for `gh_env.has_workflow_scope`.
6. `test_has_workflow_scope_false_on_gh_dependency_failure` — `run` raises `FileNotFoundError`/`TimeoutExpired`/returns garbage stdout → `False`, never an exception (gh itself failing is a dependency failure, not a crash).
7. `test_guard_raises_only_when_both_conditions_hold` — touches workflows + no scope → raises `NeedsWorkflowScope` with a message containing `NEEDS_WORKFLOW_SCOPE` and the matched path(s); touches workflows + has scope → no-op; no workflow paths + no scope (gh itself is down) → **no-op, does not raise** (a flaky `gh auth status` must never block an unrelated push — this is the key "don't make things worse" case).
8. `test_guard_rechecks_scope_every_call_not_cached` — two calls to `guard()` in the same process with a `run` stub that answers differently each time (simulating "a token that loses the scope later, re-login without it") get different verdicts — no hidden caching masks a regression; same stub run twice with an unchanged, scoped answer gives the same (non-raising) verdict both times (repeats/idempotence).
9. `test_commit_and_push_raises_needs_workflow_scope_before_pushing` (via `repo_with_worktree`, a real git repo — the real collaborator, not a mock) — a worktree whose branch diff vs. base adds a file under `.github/workflows/`, with `workflow_scope_guard.has_workflow_scope` stubbed to `False`: `_commit_and_push` raises `NeedsWorkflowScope` and **no `git push` is attempted** (assert the remote is untouched).
10. `test_commit_and_push_still_pushes_when_scope_is_present_or_irrelevant` — same fixture, scope `True` → pushes as before (regression guard on the existing `test_commits_and_pushes_branch_when_passing` path); a diff with no workflow files and scope `False` → also still pushes (the guard must not become a generic new blocker for ordinary tickets).
11. `test_conflict_repair_returns_needs_workflow_scope_outcome_without_running_tests_or_pushing` — `repair()` with a rebase whose resulting diff touches `.github/workflows/` and no scope: returns `{"outcome": "needs_workflow_scope", ...}`, and `run_tests`/the push `_git` call are never invoked (budget/time isn't wasted on a doomed push) — this is the literal "arrives through conflict repair or a rebase, not the original build" break-it case.
12. `test_requeue_conflicted_prs_hands_off_needs_workflow_scope_instead_of_rebuilding` — `_try_conflict_repair` returning `{"outcome": "needs_workflow_scope", ...}` at each of the 3 call sites in `_requeue_conflicted_prs` results in the needs-info hand-off (not a rebuild, not a "sent back" comment, not a repeat attempt) and `continue`s past the existing repaired/later/rebuild branches.
13. `test_run_ticket_build_sets_needs_workflow_scope_flag` — `raise_mr`/`_commit_and_push` raising `NeedsWorkflowScope` inside `build()` produces `outcome == {"raised": False, "pr_url": None, "reason": ..., "needs_workflow_scope": True}`, mirroring the existing `TaskListTooVague` test.
14. `test_settle_parks_needs_workflow_scope_without_a_strike` — `settle()` on that outcome calls `_park_stuck_ticket` once (no retry-timer comment, no `_release_claim` retry path), does **not** call `_feed_breaker` (matches `too_vague`'s existing behavior — this isn't the ticket's fault), and does trigger a redispatch scan (freeing this machine for other tickets).
15. `test_needs_workflow_scope_ticket_is_excluded_from_future_dispatch` — after the hand-off, `ticket_policy.needs_person()` is `True` for the ticket's labels, so `_unclaimed_ready_tickets.eligible()` and `_requeue_conflicted_prs`'s own `needs_person` check both skip it on the next scan — this is "isn't re-dispatched on the retry timer," verified end-to-end rather than assumed.
16. `test_breaker_exempt_covers_needs_workflow_scope` — the existing `BREAKER_EXEMPT` self-check test (`lib/tests/test_run_ticket.py`, walks every outcome kind) passes with the new key added and a non-empty reason string.
17. `test_build_only_line_roundtrips_needs_workflow_scope` — `build_only_line()` includes the flag when present, mirroring the existing round-trip test for `too_vague`/`env_missing` (box-build cross-VM propagation).
18. `test_auto_merge_policy_asks_on_workflow_file_change` — a PR whose files include `.github/workflows/ci.yml` against the **updated** `config/auto_merge.json` is judged `"ask"` with a reason naming the path — direct acceptance-criterion-3 test, added alongside existing cases in `lib/tests/test_auto_merge_policy.py`.
19. `test_auto_merge_policy_asks_on_new_workflow_file` — same, but the file is newly added (status `A`), not edited — covers "A ticket that only creates a new workflow file."

## Task List

1. `lib/gh_env.py`: add public `has_workflow_scope(auth_status=None, run=subprocess.run) -> bool`, moved verbatim from `project_onboard._check_workflow_scope`.
2. `lib/project_onboard.py`: replace the function body at line 835 with `_check_workflow_scope = gh_env.has_workflow_scope` (import `gh_env`); no other call sites change.
3. New `lib/workflow_scope_guard.py`: `WORKFLOW_PREFIX`, `touches_workflows(paths)`, `NeedsWorkflowScope`, `guard(paths, *, run=subprocess.run)`.
4. `lib/mr_raiser.py::_commit_and_push`: after staging/commit, before the `git push` call, compute the branch's changed paths via `test_change_rule.changes_in(worktree_path, base)` (base from `MARVIN_BASE` with an `origin/` prefix stripped, default `"main"`) and call `workflow_scope_guard.guard(...)`.
5. `lib/conflict_repair.py::repair()`: after computing `changed` (line 245), call the guard; on `NeedsWorkflowScope`, return `{"outcome": "needs_workflow_scope", "files": ..., "reason": ..., "cost_usd": model_cost}` instead of proceeding to `run_tests`/push.
6. `lib/ticket_pipeline.py::_requeue_conflicted_prs`: add a `_hand_off_needs_workflow_scope(issue_number, repo, fix, pr_number)` helper (local `import run_ticket`, calls `_park_stuck_ticket`); call it + `continue` at each of the 3 `fix = _try_conflict_repair(...)` sites, ahead of the existing `"repaired"` branches.
7. `lib/run_ticket.py`: import `NeedsWorkflowScope`; add an `except NeedsWorkflowScope` clause in `build()` setting `outcome["needs_workflow_scope"] = True`; add a `settle()` branch that calls `_park_stuck_ticket` (no `_feed_breaker`) and returns; add `"needs_workflow_scope"` to `BREAKER_EXEMPT` and to `build_only_line`'s `keep` key tuple.
8. `config/auto_merge.json`: add `".github/workflows/**"` to the `"core"` list.
9. Write and land the tests in the list above (TDD: each written and shown failing before its corresponding code change lands).
10. PR description: carry the `route`/`scope` Decisions block as shown above, and a plain-text note (not a Decision — it's an action, not a choice) that the shared `~/.claude/.gh-token` still needs manual rotation to add the `workflow` scope before route A is fully live.