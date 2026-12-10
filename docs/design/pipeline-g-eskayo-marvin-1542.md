## North-star fit

**Reuses, before adding anything new:**
- `mr_raiser.raise_mr`/`review_blocked_findings`/`_default_open_draft_pr`/`_default_open_pr`'s existing "already exists" fallback (`lib/mr_raiser.py:241-301`) — the draft-vs-ready branching, the findings-list PR body, and the update-in-place-on-"already exists" logic already do almost everything this ticket needs; they just never get a second chance to run.
- `ticket_evidence.evidence_for`/`verdict` (`lib/ticket_evidence.py`) — the "looks-done → never dispatch, a human closes it" philosophy already covers "superseded" for every other ticket kind; reused unchanged rather than inventing a close-it-automatically path.
- `conflict_repair.attempt`/`_requeue_conflicted_prs` (`lib/ticket_pipeline.py:318-464`) — the existing cheap-rebase-then-report-not-rebuild machinery, extended to recognise draft PRs instead of writing a second conflict handler.
- `ticket_agents.plan_stale_claims` (`lib/ticket_agents.py:137-176`) — the existing idle-claim releaser already frees a review-findings ticket's claim (seen live in #1542's own comment thread); no new liveness/claim mechanism needed.
- `sandbox_orchestration.execute_ticket`'s round-reuse feedback mechanism (`_saved_plan`, `_round_feedback`, `fix_these`, `lib/sandbox_orchestration.py:239-360`) — fixing findings is modelled as one more round of the *same* iterate loop, not a new build mode.
- `run_ticket.settle()`'s existing `outcome.get("draft")`/`env_missing` branches (`lib/run_ticket.py:391-455`) — the "not a strike, claim stays" and "not the ticket's fault, release, no strike" shapes already exist; the new paths return outcomes that fit those branches rather than adding new ones where avoidable.

**Why this is the simplest sufficient approach:** the root cause is narrow — `ticket_evidence`'s in-flight check (correctly, for every *other* ticket) treats a ticket's own open PR as "someone's already on it, don't touch." For a review-findings ticket that open PR *is* the unit of work, so the fix is a small, targeted exception to that one check plus a worktree-creation path that continues the branch instead of rebuilding it — not a parallel pipeline.

**Where it spends/saves:** spends one extra `gh pr view` per review-findings candidate per scan (small, bounded by how many drafts exist — "eight" per the ticket). Saves the ~6 hours of machine time per ticket Gil measured being thrown away nightly, and saves a full re-plan call (`_saved_plan` finds the committed design doc on the existing branch, so the flagship planning call is skipped exactly as round 2/3 already skip it).

**Phone-OS / capability:** this is pipeline-internal; it doesn't touch the phone-OS surface. It leaves Gil more capable: mornings show finished work instead of a bigger "built and parked" pile, which is the whole point Gil stated.

**Which machine:** unchanged — runs wherever `ticket_pipeline.py`'s normal machine selection already sends it (MARVIN_MACHINES / a project's profile machines); no new machine-routing logic.

## Decisions

<!-- marvin:decisions -->
### lane: How should review-findings tickets compete for a dispatch slot against new builds?
- [ ] A: Mixed into the normal priority-ordered queue (same `_order_key`: priority label, bug, urgency score, age) — a finish-the-draft ticket can still wait behind a p0
- [ ] B: Its own one-at-a-time lane, dispatched before normal builds (same shape as the research lane, #1470) — "finish before starting new" is enforced structurally

### round_cap: How many review-findings rounds before a still-not-clean draft is parked to a person instead of waiting for the next idle-claim release?
- [ ] A: 3 (matches `MAX_REENGAGE_ATTEMPTS` and `max_iterations` elsewhere)
- [ ] B: 5
- [ ] C: No cap — it stays an open draft indefinitely, re-tried only whenever its claim goes idle again (cheap, since that's hours apart)

## Tests to write FIRST

In `lib/tests/test_ticket_pipeline.py`:
1. **[ticket bullet 1]** A ticket with `review-findings` + an open draft PR whose body lists 2 findings, dispatched and fixed to 1 remaining → stays a draft, PR body's findings list shows only the 1 remaining, never `gh pr ready`'d. (Mostly exercises existing `mr_raiser` code reached from the new dispatch path — covered end-to-end via `run_ticket`.)
2. **[ticket bullet 2]** `_requeue_conflicted_prs` extended: a PR carrying `review-findings` whose `mergeable == "CONFLICTING"` goes through `conflict_repair.attempt` same as today; on repair failure it gets a conflict comment and **no** `needs-reengagement` label (proves it's never silently rebuilt).
3. **[ticket bullet 3]** A ticket whose evidence (minus its own open-pr) shows a merged PR/commit claiming it (superseded) is excluded from the review-findings pool, same log line as any other "looks-done" skip.
4. **[ticket bullet 4 — claim race]** Two concurrent reads of the pool see the same review-findings ticket; `_claim_is_ours_alone` backs one off (reuses the existing guard, asserted against this new pool).
5. Candidate-selection unit test: `_unclaimed_ready_tickets` keeps a review-findings ticket whose only evidence is its own draft (branch match on `sandbox_orchestration._branch_for`), and still drops it if a *different* open PR also references it.
6. A review-findings PR already turned `isDraft: False` by a person (or closed) by the time of the selection check → dropped from the pool, stale `review-findings` label best-effort removed, no dispatch.

In `lib/tests/test_run_ticket.py`:
7. `build()` branches to the review-findings path only when the ticket currently carries the label (fresh `gh issue view`, not the stale label from selection time — covers the "stale state" race).
8. **[ticket bullet 3, race variant]** Ticket closed between selection and dispatch → `build()` returns a no-run outcome, no strike, no comment implying failure.
9. **[ticket bullet 4]** `_create_worktree_from_branch` finds an existing worktree at the conventional path with uncommitted changes or commits ahead of `origin/<branch>` → refuses (returns a reason), `run_ticket` releases the claim with no strike and no deletion of anything; a *clean* existing worktree (matches origin exactly) is reused without complaint.
10. The PR for this ticket's branch is missing, closed, or already `isDraft: False` at dispatch time → treated as stale bookkeeping: label cleared, claim released, no strike, no model run spent.
11. **[malformed input]** The draft PR's body has no parseable `<!-- marvin:review-findings -->` block (hand-edited) → `parse_open_findings` returns `[]`, and `build()` treats empty findings as "nothing to fix," not as "fixed everything" — parks to a person rather than silently closing out or looping.
12. **[huge input]** A findings list of 60+ items round-trips through `_format_open_findings`/`parse_open_findings` without truncation changing *what gets fixed* (display caps, like `MAX_PARK_FINDINGS`, must never silently drop a finding from the work itself).
13. **[dependency failure]** `gh pr view` for the branch fails (network/GitHub hiccup) at dispatch time → treated as "try again next scan," not as "no PR, clear the label."
14. **[wrong machine]** A machine lacking a project's required tool still raises `EnvMissing` before any worktree work for a review-findings ticket, exactly as for a normal ticket (existing path, asserted unchanged with the new branch added ahead of it).
15. `settle()`'s new outcome key (e.g. `branch_unavailable`) releases the claim with no strike and no breaker feed, same shape as `env_missing`.
16. **[round cap, ties to Decision `round_cap`]** A ticket whose review keeps finding *new* must-fix issues round after round hits the cap and is parked to a person with the current findings attached, instead of looping forever across idle-release cycles.

In `lib/tests/test_sandbox_orchestration.py`:
17. `_create_worktree_from_branch` on a branch that exists only on `origin` (the common case — the first build's worktree was already retired) checks it out via `git worktree add -B` with no `-b`/no force-delete-and-recreate, and does **not** touch `refs/rescue/*` (there is nothing to rescue — it's continuing, not discarding).
18. `execute_review_findings_ticket` seeds round 1's `feedback` from the given findings (`fix_these`) so `_default_executor`'s existing `_round_feedback`/`_saved_plan` reuse-plan path engages without a fresh flagship planning call (assert the planner call is skipped when the design doc is already on the checked-out branch).
19. **[ticket bullet 5 — vague finding]** A finding like "weak tests" produces *some* concrete diff from the executor (not a no-op), and the next round's review re-judges the result on its own merits — i.e. the loop doesn't special-case vague wording; it already works through the ordinary review→fix_these cycle. Assert no vague-finding-specific branching was added (this needs no new code, only a test proving the generic path handles it).
20. `_iterate` (the extracted loop body) returns byte-identical result shape whether called from `execute_ticket` (fresh worktree, `feedback=None`) or `execute_review_findings_ticket` (continued worktree, seeded `feedback`) — a refactor-safety test so the extraction can't silently change `execute_ticket`'s existing behaviour.

In `lib/tests/test_mr_raiser.py`:
21. `_format_open_findings` embeds a `<!-- marvin:review-findings -->` block; `parse_open_findings` recovers the exact list, including the huge/empty/malformed cases from above.
22. `_default_open_pr`'s "already exists" fallback, when the found PR `isDraft: True`, calls `gh pr ready` and removes `review-findings` from both the PR and the issue; when `isDraft: False` (an ordinary rework-after-send-back), behaves exactly as it does today (no regression).
23. `review_blocked_findings([])` / a clean `execution_result` still routes through the *existing* non-draft path unchanged (regression guard for the refactor touching this file).

In `lib/tests/test_ticket_evidence.py`:
24. `evidence_for`'s open-pr entries now carry `branch` (the PR's `headRefName`); existing assertions on `kind`/`ref`/`verdict` are unaffected (explicit regression test).

## Task List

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