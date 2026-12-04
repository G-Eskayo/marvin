## North-star fit

**Reuses before adding anything new:**
- `lib/ticket_pipeline.py::_unclaimed_ready_tickets` (lines 168–219) already has a parallel case for a ticket that must *not* be treated as "work already exists" despite its open PR — the `needs-reengagement`/`sent_back` branch (lines 192–200), which filters `ticket_evidence` to `("commit", "merged-pr")` so the ticket re-enters the dispatch pool. A `review-findings` branch alongside it is the same shape of fix, not a new mechanism.
- The entire claim/race/breaker/scan machinery (`_claim`, `_claim_is_ours_alone`, `_scan_lock`, `failure_breaker`, `redispatch_trigger`) needs **zero changes** — because the unit dispatched stays a GitHub issue number (`run_ticket.py <issue_number>`), finishing a draft is just a different code path inside `run_ticket.py::build()`, selected once the ticket's deterministic branch (`sandbox_orchestration._branch_for`) already has an open `review-findings` PR.
- `lib/conflict_repair.py::repair`/`attempt` (already used by `ticket_pipeline._try_conflict_repair`) is reused verbatim for "rebase first, report a genuine conflict on the PR, never silently rebuild" — it already rebases in a scratch worktree, tries safe + model-assisted resolution, tests, and pushes with `--force-with-lease`, returning `rebuild`/`later`/`repaired` without ever touching the shared checkout. No new conflict logic is written.
- `settle()` in `lib/run_ticket.py` (line ~448, the `elif outcome.get("draft"):` branch from #1502) already records "draft PR raised/updated, review findings open" as *not* a strike and *not* a breaker success. A "still has findings" outcome from this ticket's new code reuses that branch unchanged by setting the same `draft: True` key; a "fully fixed" outcome reuses the existing plain-success branch by **not** setting it — zero new `settle()` code.
- `lib/mr_raiser.py`'s `_format_open_findings`, `_pr_body`, `REVIEW_BLOCKED`, `REVIEW_FINDINGS_LABEL`, `_add_label`, and `_commit_and_push` (force-with-lease on `pipeline/` branches) are reused as-is; only an inverse parser (`parse_open_findings`) and two new finalize helpers are added alongside them.
- `lib/pr_ticket_check.py::ticket_refs` is reused to read the ticket a draft PR names, instead of writing a second "Part of #N" regex.
- `lib/sandbox_orchestration.py::execute_ticket`'s round loop (plan-reuse via `_saved_plan`, `_round_feedback`, measure/compare/test-change-rule/review) is reused **unchanged** by adding one new way to obtain the starting worktree (checkout the existing branch) and one new way to seed `feedback` (the draft's own findings) — not a second implementation of the loop.

**Why this is the simplest sufficient approach:** every other option considered (a brand-new dispatch system for PRs, a separate script invoked outside `run_ticket.py`, folding drafts into the `needs-reengagement`/rebuild path) either duplicates machinery that already exists per-ticket, or — in the rebuild case — actively defeats the ticket's purpose by discarding the very work #1502 preserved behind "Part of" instead of "Closes". Treating "finish the draft" as one more branch inside the existing per-ticket pipeline is the smallest change that satisfies every acceptance criterion.

**Where it spends/saves resources:** it saves machine time twice over — it stops throwing away builds that already cost ~6h (the problem statement), and it reuses `_saved_plan`'s round-2/3 behavior (feedback-only, no re-planning call) rather than spending a fresh flagship planning call to resume. It spends one extra `conflict_repair.repair` attempt per dispatched draft (already budgeted at `MAX_PER_SCAN` repairs per scan) and, per the open decision below, a capped number of extra `execute_ticket`-style rounds per draft.

**Phone-OS direction:** neutral — this is pipeline plumbing, not reachable/linkable surface.

**More capable or more passive:** more capable. Gil currently finishes these by hand ("only because a person-led session did it by hand"); this returns that four-draftsa-night cost to the machine without removing his say — a person-made rebase conflict or a closed ticket still gets reported to a person rather than silently resolved.

## Decisions

Four things the ticket doesn't pin down; each needs the owner's call before this can be approved.

## Decisions
<!-- marvin:decisions -->
### cap: How many times should the pipeline try to finish the same draft before giving up and parking it?
- [ ] A: 3, same as `MAX_REENGAGE_ATTEMPTS` for sent-back rebuilds
- [ ] B: 5
- [ ] C: No cap — keep retrying every scan until it clears or a person intervenes

### close-mechanism: A draft's ticket is closed or superseded. What should happen to the draft PR?
- [ ] A: Comment explaining why, add a label, leave it for a person to close by hand
- [ ] B: Comment explaining why, then `gh pr close` it automatically
- [ ] C: Comment explaining why, add a label, and auto-close only after it's sat flagged N days with no objection

### close-label: Which label marks a draft flagged for closing?
- [ ] A: Reuse `needs-info` (already means "needs a person")
- [ ] B: A new label, e.g. `needs-closing`

### unparseable-findings: The PR body's findings list can't be parsed (hand-edited into an unexpected format)
- [ ] A: Run a fresh review with no seeded findings (let review re-derive the truth), never mark ready purely from the parse
- [ ] B: Treat it like a closed ticket: comment, flag for a person, don't run
</br>

## Tests to write first

One per "How we'll try to break it" bullet, plus the misuse cases the section didn't name.

1. **Two findings fixed, one not** → the PR stays a draft; its body's findings list is rewritten to just the one remaining; `gh pr ready` is never called.
2. **All findings fixed, tests/metrics/review all clean** → `gh pr ready` is called, the body's "Part of" becomes "Closes", `review-findings` is removed from the PR, and the outcome has no `draft` key (reuses the plain-success `settle()` branch).
3. **Main moved under the draft, a safe conflict** (`conflict_repair.repair` → `repaired`) → the branch is rebased and pushed before any fix round runs; finishing proceeds normally.
4. **Main moved under the draft, a genuine unresolved conflict** (`repair` → `rebuild`) → a comment names the conflicting files on the PR; no worktree is created, no commit is made, no force-push happens — never a silent rebuild.
5. **The draft's ticket is already closed** → no worktree is created, no round runs; the draft is flagged per the `close-mechanism`/`close-label` decision.
6. **The draft's ticket was superseded** (closed, `stateReason` not "completed") → same no-run, flag-to-close path as #5.
7. **A draft already claimed by a live run** (`claimed:<machine>` present on the ticket) → `_unclaimed_ready_tickets` still excludes it; this dispatch never starts a second run on the same branch.
8. **A vague finding ("weak tests")** → the fix round's commit/comment states what changed for it, and the subsequent review call re-judges it fresh rather than trusting the executor's own claim that it's fixed.
9. **Empty or unparseable findings list on the PR body** → never silently marks ready from the empty parse; behaves per the `unparseable-findings` decision (runs a fresh review, or flags for a person) — not "nothing to fix, ready."
10. **A huge findings list** → every item survives into the updated body/park comment (capped display with a "+N more" marker, mirroring `_park_stuck_ticket`'s `MAX_PARK_FINDINGS`), never silently dropped.
11. **A `gh` call fails partway** (e.g., push succeeds but `gh pr ready` fails) → the outcome is not reported as finished; the PR is left exactly as it was, not in some half-ready, half-draft state.
12. **Repeat dispatch of an already-finished draft** (idempotency) → on re-entry the PR is no longer a draft / no longer carries `review-findings`; the run exits without touching the PR or erroring.
13. **Concurrency: two machines' scans claim the same review-findings ticket** → the existing `_claim`/`_claim_is_ours_alone` race check leaves exactly one with the claim; the review-findings eligibility change doesn't bypass this guard.
14. **Stale state: the PR's `headRefOid` changes between read and push** (a person pushed manually mid-run) → the push uses `--force-with-lease` and is refused rather than silently overwriting the newer commit; reported as a failure, not a success.
15. **A person marks the PR ready (or removes `review-findings`) while a fix round is mid-flight** → right before the final ready/edit/push, the run re-reads current draft/label state and backs off without re-editing.
16. **Wrong machine / missing environment for this ticket's project** → the resume path fails the same `env_missing` way a fresh build would, handing off to a capable machine rather than reporting the draft abandoned.
17. **The attempt cap (Decision: `cap`) is reached without clearing** → the ticket is parked exactly like `_park_stuck_ticket`'s existing behavior (needs-info, claim and `ready-for-agent` dropped), not retried forever.
18. **A box build finishes/updates a draft** → `box_build.py::classify()`'s outcome-key whitelist (currently missing `"draft"` — a pre-existing gap found while reading this code) carries the draft/finished flags across the VM boundary so `settle()` on the dispatching Mac sees the real outcome, not a false plain-success.

## Task List

1. `lib/ticket_pipeline.py::_unclaimed_ready_tickets` — add a `review-findings` branch alongside the existing `sent_back` filter (lines 192–200): when a ticket carries `review-findings`, filter its `ticket_evidence` to `("commit", "merged-pr")` so its own open draft PR no longer blocks re-dispatch, capped per the `cap` decision (reusing/extending the `MAX_REENGAGE_ATTEMPTS`-style counter and skip-with-log message).
2. `lib/sandbox_orchestration.py` — add `_checkout_existing_branch(repo_path, branch, base_branch)`: fetches `origin/<branch>` and `origin/<base_branch>`, checks out the branch into the deterministic worktree path with `git worktree add -B <branch> <path> origin/<branch>` (no `_preserve_prior_attempt`, no `git branch -D` — nothing is being discarded), seeds `node_modules`. Add `resume_branch` and `seed_feedback` params to `execute_ticket`: when `resume_branch` is set, call this instead of `_create_worktree`, and seed the loop's `feedback` variable from `seed_feedback` instead of `None`. The rest of `execute_ticket`'s body (baseline/measure/compare/test-change-rule/review loop) is untouched.
3. `lib/mr_raiser.py` — add `parse_open_findings(pr_body)` (the inverse of `_format_open_findings`; returns `[]`/`None`-signal on an unrecognized format per the `unparseable-findings` decision). Add `finish_draft_pr(...)`: rewrites the PR body swapping "Part of" → "Closes" and the findings section for a normal `_format_code_review` block, `gh pr edit`, `gh pr ready`, removes `review-findings`, comments. Add `update_draft_findings(...)`: `gh pr edit` with `_format_open_findings(remaining)`, keeps draft + label, comments the fixed/remaining counts.
4. `lib/mr_raiser.py` or a small new module — add the closed/superseded-ticket check and the flag-to-close action per the `close-mechanism`/`close-label` decisions, called before any worktree is touched.
5. `lib/conflict_repair.py` / `lib/ticket_pipeline.py` — promote `_try_conflict_repair` to a importable function (or call it as-is from `run_ticket.py`) so the new draft path reuses the exact rebase-then-report pattern; on `rebuild`/`later` outcome, comment on the PR naming the files and stop before creating any worktree.
6. `lib/run_ticket.py::build()` — at entry, detect an open `review-findings` draft on this ticket's deterministic branch (`gh pr view <branch>`); if found, branch into the new draft-finishing path: closed/superseded check (step 4) → conflict repair (step 5) → `parse_open_findings` → `execute_ticket(resume_branch=..., seed_feedback=...)` (step 2) → commit/push (reuse `_commit_and_push`) → finalize via `finish_draft_pr` or `update_draft_findings` (step 3), with the fresh re-check of draft/label state immediately before the final destructive calls (test 15) and `--force-with-lease` honesty on push failure (test 14). The outcome dict sets `draft: True` only when findings remain, so `settle()` needs no changes.
7. `lib/box_build.py::classify()` — add `"draft"` (and any new finish-specific keys the outcome dict gains) to the outcome-key whitelist, closing the gap found in research where a box-built draft's flag was silently dropped before `settle()`.
8. Write the tests listed above in `lib/tests/test_ticket_pipeline.py`, `lib/tests/test_sandbox_orchestration.py`, `lib/tests/test_mr_raiser.py`, `lib/tests/test_run_ticket.py`, and `lib/tests/test_box_build.py`, against real temp git repos (mirroring `repo_with_worktree` in `test_mr_raiser.py`) rather than mocks, before writing the corresponding implementation.
9. Update `CONTEXT.md` with the new "finish a review-findings draft" decision record once built, following the existing #1502 entry's style.