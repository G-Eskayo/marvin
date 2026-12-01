## North-star fit

**Reuses, before adding anything new:**
- `lib/ticket_policy.py: retry_backoff_s/retry_marker/retry_not_before/automated_comment` — the exact comment-marker backoff machinery `run_ticket.py` already uses for the `timed_out` and `model_unavailable` outcomes. The evidence-only retry reuses it unchanged instead of inventing a second scheduling mechanism.
- `lib/sandbox_orchestration.py: _design_doc_path/_task_list_path` — the existing precedent of a small file riding inside the worktree's own commit so a later process (even on the other Mac) can read back what an earlier attempt produced. The new "comparison sidecar" follows the same shape.
- `lib/mr_raiser.py: _commit_and_push` — already idempotent (re-running it with nothing new to commit just re-pushes the same tip). Exporting it lets `run_ticket.py` push passing code to origin *before* risking a capture timeout, with no new git logic.
- `lib/cleanup_sweep.py: decide_worktree` — extended with one more "keep" reason, not replaced.
- `lib/purpose_metrics.py: _pipeline_verify_timeouts` / `_replanned_tickets` — the ticket-stages-reading, `MEASURES`-registration pattern this ticket's own metric slots directly into.
- `lib/ticket_pipeline.py`'s whole scan/claim/backoff loop — **zero changes**. The retry re-enters through the same `ready-for-agent` + unclaimed + backoff-comment path every other retry already uses; "a quiet moment" is already handled by `evidence_capture.run_timed`'s existing test-slot wait (`SLOT_WAIT_CAP_S`), and "on the other Mac" falls out for free once the code is on origin.

**Why simplest sufficient:** the alternative is a dedicated resume command and a new state store duplicating claim/backoff/worktree logic that already exists. Instead, `run_ticket.py build()` learns to read one more signal from the ledger it and everything else already reads (`ticket_stages`): "the last thing that happened to this ticket was an evidence timeout" ⇒ skip planning, recreate/reuse the worktree from the branch already pushed to origin, redo only the capture.

**Resources:** removes the pipeline's most expensive repeated cost (a flagship plan + Haiku execute call) for exactly the failure mode that least deserves it; spends a little more disk/network (one earlier commit+push, one small JSON sidecar) and a few more git/gh calls on the retry path — strictly cheaper than a model run.

**Phone-OS direction:** a ticket's progress now survives a slow step and can resume on whichever machine is free — the "reachable from anywhere, proactive, reliable" shape of north star 2. Nothing here is Mac-specific.

**Which machine:** unchanged. `ticket_pipeline.py`'s existing dispatch still decides where the ticket runs (mini first, laptop second); this only changes what a machine does once code has already passed there.

**User capability:** pure infrastructure — fewer wasted builds, no silently-vanished work. Doesn't change what Gil does or learns either way.

**No Decisions section:** nothing in the ticket is genuinely open after reading the code — every choice resolves to "reuse the existing mechanism" (dispatch, backoff, worktree naming, sidecar-in-commit). Retry-count caps etc. are ordinary tunable constants, the same kind of call `MAX_CONSECUTIVE_RETRIES`/`MAX_REENGAGE_ATTEMPTS` already made without escalating.

## Tests first (one per break-it case, plus misuse the section didn't name)

1. **Evidence times out twice, then succeeds:** exactly one "planning call" stage event across all three `build()` calls for the ticket; each timeout releases the claim and posts a backoff comment; the third call reuses the pushed branch (no second `execute_ticket`); one PR opens.
2. **Evidence never finishes:** after `MAX_EVIDENCE_RETRIES` timeouts, the PR opens anyway and its body's Test Results section reads `test evidence couldn't be captured: <reason>` (not "Not available.") — requires fixing `mr_raiser._format_test_results` to surface `notes` when `total is None`.
3. **Worktree deleted between attempts:** delete the directory before the retry; `build()` recreates it from the already-pushed branch with no new planning call. `cleanup_sweep.decide_worktree(wt, pr_state=None, claimed=False, evidence_pending=True)` returns `"keep"`; once the ticket's last stage event is no longer an evidence-timeout (succeeded or gave up), a later sweep is free to act normally.
4. **Base branch moved, rebase is clean:** retry rebases, force-pushes (`mr_raiser.commit_and_push`), and evidence runs against the rebased tree; still no new planning call.
5. **Base branch moved, rebase conflicts:** rebase is aborted, a "stale" comment is posted, and the ticket falls back to one full `execute_ticket` run (the one legitimate case a second planning call is allowed) — verify it's visible on the ticket, never silent.
6. **Ticket closed by someone else:** at fast-path entry and again at the final give-up point, a closed ticket produces no PR, no failure comment, no breaker entry — just a quiet stage note.
7. **Concurrency / repeats:** the new fast path never bypasses `ticket_pipeline._claim`/`_claim_is_ours_alone`/the scan lock — it only changes what `run_ticket.py build()` does once a ticket is already claimed and dispatched normally.
8. **Stale/corrupted state:** a missing or unreadable comparison sidecar on the pushed branch makes `_resume_for_evidence` return `None` (safe fallback to a full rebuild), never a crash.
9. **A person's own comment mid-retry:** `_trailing_evidence_timeouts` stops walking at the first non-bot comment (reusing `ticket_policy.automated_comment`), exactly like the existing `_trailing_streaks`, so a human reply isn't miscounted into the retry cap.
10. **Bad/malformed ticket-stages data:** `_pending_evidence_retry` on unreadable/non-list JSON returns `False` (reuses `ticket_stages.read_stages`'s existing `[]`-on-error behavior).
11. **Regression guard:** a `TestTimedOut` raised from *inside* `execute_ticket` (code not yet passing) still takes the old `timed_out` branch unchanged — the two timeout kinds must not bleed into each other.
12. **`_format_test_results` regression:** unchanged output for a bare `None` and for `{"total": None}` with no `notes`.
13. **Purpose metric:** zero merged PRs with nonzero planning starts doesn't crash; no ticket-stages at all returns `0.0`; `"agent-builds-per-merged-pr"` is resolvable via `purpose_metrics.MEASURES`/`outcome_gap`.
14. **Real collaborator, not a mock:** worktree/branch/rebase operations exercise real `git` plumbing (as the existing `test_sandbox_orchestration.py`/`test_run_ticket.py` already do), and GitHub search-query syntax for the merged-PR count is checked against `gh`'s real behavior, not assumed.

## Task List

1. `lib/mr_raiser.py`: export `_commit_and_push` as `commit_and_push`; fix `_format_test_results` to show `notes` when `total is None` instead of collapsing to "Not available."
2. `lib/run_ticket.py`: add `EVIDENCE_TIMEOUT_MARKER`, `EVIDENCE_STAGE_DETAIL_PREFIX`, `MAX_EVIDENCE_RETRIES`; add `_pending_evidence_retry`, `has_pending_evidence_retry` (public, for cleanup_sweep), `_ticket_closed`, `_write_evidence_sidecar`/`_read_evidence_sidecar` (path via `sandbox_orchestration._doc_slug`), `_resume_for_evidence` (worktree reuse/recreate, rebase-or-stale), `_trailing_evidence_timeouts`, `_raise_with_missing_evidence`.
3. `lib/run_ticket.py: build()`: wire the fast-path check before the existing clone/measure/`execute_ticket` block; call `mr_raiser.commit_and_push` + write the sidecar right after `result["passing"]`; wrap the evidence-capture calls in their own `try/except TestTimedOut` returning a new `evidence_timed_out` outcome.
4. `lib/run_ticket.py: settle()`: add `evidence_timed_out` branch (backoff-and-release under the cap; give up via `_raise_with_missing_evidence` at the cap) and `ticket_closed` branch (quiet release, stage note only).
5. `lib/cleanup_sweep.py`: extend `decide_worktree` with an `evidence_pending` early "keep"; compute it in `sweep_worktrees` via `run_ticket.has_pending_evidence_retry` (local file read only, no new GitHub call).
6. `lib/purpose_metrics.py`: add `_agent_builds_per_merged_prs` (+ a small `_merged_pr_count` GitHub-search helper, injectable like `_ci_python_minutes`'s `fetch`); register `MEASURES["agent-builds-per-merged-pr"]`.
7. Tests: extend `lib/tests/test_run_ticket.py`, `test_mr_raiser.py`, `test_cleanup_sweep.py`, `test_purpose_metrics.py` per the list above.
8. Measure the ticket's stated historical baseline (`now=2026-10-30`, `days=7`) with the new probe against `ticket-stages`, then `gh issue edit 882` to replace "to be measured…" with the real number and move `Check on` to 7 days after this PR merges, so `purpose_metrics.outcome_gap` stops flagging it.
9. Spot-check `docs/life-of-a-ticket.md`'s Retry-loop/red-list text for the old "timed-out = full rebuild" description; update only if it now reads as wrong.