1. `lib/ticket_evidence.py`: add `"branch": pr.get("headRefName")` to open-pr evidence entries in `evidence_for()`. (Test 24.)
2. `lib/mr_raiser.py`:
   a. `_format_open_findings` / new `parse_open_findings(pr_body) -> list[str]`: hidden `<!-- marvin:review-findings -->` block, round-trip tested. (Tests 11, 12, 21.)
   b. `_default_open_pr`'s "already exists" branch: fetch `isDraft` too; when `True`, call `gh pr ready <url>`, remove `review-findings` from PR + issue, then edit as today. (Test 22.)
   c. `_default_comment_on_ticket`: best-effort remove `review-findings` alongside the existing `needs-reengagement` removal.
3. `lib/sandbox_orchestration.py`:
   a. Extract `execute_ticket`'s iteration body into `_iterate(worktree_path, ticket_ref, subsystem, measure, executor, max_iterations, base_branch, reviewer, feedback=None)`; `execute_ticket` becomes a thin wrapper (worktree + baseline + `_iterate`). (Test 20.)
   b. New `_create_worktree_from_branch(repo_path, ticket_ref, base_branch)`: fetch `origin/<branch>`, guard against a dirty/ahead-of-remote existing local worktree (refuse, don't delete), `git worktree add -B <branch> <path> origin/<branch>`, seed node_modules. Returns `(path, None)` or `(None, reason)`. (Tests 9, 17.)
   c. New `execute_review_findings_ticket(ticket_ref, subsystem, measure, findings, executor=None, repo_path=None, max_iterations=3, base_branch="main", reviewer=None)`: uses (b), seeds round-1 `feedback={"verdict": "code review found must-fix issues", "fix_these": findings, "passing": False}`, calls `_iterate`. On (b) failure returns `{"passing": False, "worktree_path": None, "final_comparison": None, "explanation": reason, "branch_unavailable": True}`. (Tests 15, 18.)
4. `lib/run_ticket.py`:
   a. `build()`: fetch the ticket's current labels + state fresh; if closed, no-run outcome. (Test 8.)
   b. If `review-findings` present: look up the branch's PR (`url,isDraft,state,body`); if not open+draft, clear the stale label, release, no run. (Tests 6, 10.) Else `parse_open_findings` the body; if empty, park to a person instead of guessing. (Test 11.) Else call `execute_review_findings_ticket(...)` instead of `execute_ticket(...)`, then the *same* `raise_mr(...)` call as today.
   c. `settle()`: add an `outcome.get("branch_unavailable")` branch mirroring `env_missing` (release, no strike, record stage, redispatch). (Test 15.)
   d. Round-cap counting for review-findings rounds (per Decision `round_cap`), parking via the existing `_park_stuck_ticket` once the cap is hit. (Test 16.)
5. `lib/ticket_pipeline.py`:
   a. Import `mr_raiser.REVIEW_FINDINGS_LABEL` and `sandbox_orchestration._branch_for`.
   b. `_unclaimed_ready_tickets()`: add the `review_findings` special case to the existing evidence-filter loop — strip the ticket's own-branch open-pr evidence before computing `verdict`, so a clean draft re-enters `ready` the same way `sent_back`/`regression` tickets already do. (Tests 3, 5.)
   c. After that filter, one `gh pr view <branch> --json isDraft,mergeable,state` per surviving review-findings candidate: drop + best-effort label-clean if not open+draft; drop (log, let conflict-requeue handle it) if `mergeable == "CONFLICTING"`. (Tests 2, 6.)
   d. Apply the `lane` Decision: either leave ordering to the existing `_order_key` (option A) or prepend one review-findings ticket per scan ahead of normal builds, mirroring the research-lane pattern at `lib/ticket_pipeline.py:212-219` (option B).
   e. `_requeue_conflicted_prs`: widen the PR listing's `--json` fields with `labels`; recognise a `review-findings`-labelled PR (via a `Part of #N` regex alongside the existing `Closes` one) for the conflict scan; on repair failure for such a PR, comment reporting the conflict and **skip** the `needs-reengagement` add (never triggers a rebuild). (Test 2.)
6. Run the full Python suite (not just the touched modules) plus the merge-gate's mutation check, per the standing "full suites before a hand-merge" / "tests try to break it" rules — this ticket changes claim/dispatch logic shared by every project on the pipeline.

TOO_VAGUE: not applicable — plan above is concrete.