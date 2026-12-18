## North-star fit

- **Reuses**: the stacked-PR definition already built for auto-restack — `dashboard/webhook-server/restack.js`'s `stackLayers()` (lines 39–57): *"a stacked PR is one whose base branch is another open PR's head branch"* — ported to Python as a small pure helper. Also reuses `conflict_repair.attempt`'s existing budget/state machinery (`lib/conflict_repair.py:341`) and `ticket_pipeline._requeue_conflicted_prs`/`_try_conflict_repair` (`lib/ticket_pipeline.py:470,526`), the "cheap fix before any rebuild" pattern from #314 — extended, not replaced.
- **Simplest sufficient approach**: one optional parameter (`base_override`) threaded through `attempt()`, one pure helper (`_stacked_base`) with no I/O, and one early-exit branch so a stacked PR's unrepairable conflict is left for auto-restack's own push-triggered path instead of being rebuilt on main. No new files, no new network calls in the common case.
- **Cost**: near-zero — one extra JSON field (`baseRefName`) on an already-made `gh pr list` call; no new model calls; no new gh calls in the ordinary (non-ambiguous) path.
- **North star 1** (named in the ticket): minimal, reused machinery, no wasted runs. **North star 3**: prevents MARVIN from silently rewriting a stacked PR the owner already has queued — "nothing breaks silently" for a structure (PRD 1676 stacking) the owner explicitly asked for.

**Files correction**: the ticket lists `lib/conflict_repair.py` (correct) and `dashboard/webhook-server/merge.js` (incorrect). I traced the JS side and found it already handles stacking correctly, built in #1680/PR #1699:
- `post_merge_rebase.js checkOpenPrs` only conflict-checks PRs whose `baseRefName === base` (line 54) — stacked PRs are deliberately excluded from that check.
- `restack.js`/`merge.js restackBranch`/`restackRepair` already pass an explicit `parent`/`base` (the real stack base), never a hardcoded `'main'`.

The actual second file is **`lib/ticket_pipeline.py`** — `_requeue_conflicted_prs` is "the hourly conflict check" (confirmed in CONTEXT.md: *"the hourly scan... Now `conflict_repair.py`..."*), and it calls `_try_conflict_repair` → `conflict_repair.attempt` → `conflict_repair.where(repo)`, which **always** returns the project's default base branch (`"main"` for marvin), regardless of whether the PR is stacked. That hardcoded base is the actual bug; `merge.js` needs no change.

**No owner decision needed.** The two possibly-conflicting ticket sections (Task says "base PR's branch, not main"; Purpose says today it wrongly uses main) resolve consistently once the code is read: current bug = always main; fix = base ref when stacked, main otherwise (literally "What to build"'s wording). The "closed without merging" break-it case is satisfied by timing (restack.js's `closeStacked` removes the PR from the open list, usually before the next hourly scan ever sees it) rather than an extra speculative GitHub lookup — adding that lookup would be scope creep past the literal spec for a narrow race window with no lasting harm (reasoned below), so I did not add it.

## Tests first (`lib/tests/test_conflict_repair.py`, `lib/tests/test_ticket_pipeline.py`)

1. `attempt()` honors an explicit `base_override`, passing it (not `where()`'s base) to `do_repair`.
2. `attempt()` with `base_override=None` (default) is unchanged — existing `test_budget_and_memory`-style regression.
3. `attempt()` with a falsy `base_override` (`""`) falls back to `where()`'s base, same as `None` (malformed input).
4. A stacked PR (base = another open PR's head) with a **real, repairable** conflict is rebased onto its base branch, not main — real temp origin/clone (AC #2), reusing the `origin_and_clone`/`scan_repair` fixtures.
5. A three-deep stack: the middle PR is judged against the bottom's branch, the top PR against the middle's branch — each against its *direct* base, not the root or main.
6. A clean stacked PR (`mergeable: MERGEABLE` against its real base, though it differs from main) is never treated as conflicting: `_requeue_conflicted_prs` returns `[]`, no repair attempted (AC #1).
7. **Core regression**: a stacked PR whose repair against its real base fails with a genuine conflict is *not* sent back / not rebuilt "on the current main" — no `needs-reengagement` label, no "conflicts with main" comment; left as-is, stage recorded as failed. This is the exact harm the ticket names ("undoes the stack").
8. A stacked PR whose base merged and was already retargeted to main (GitHub `baseRefName == main`) is treated as an ordinary main-based PR — no special-casing, no crash (break-it bullet 1).
9. A stacked PR whose base was closed without merging, and is simply no longer present among open PRs (the base's own PR is gone) — the sweep does nothing special with it beyond existing behavior; test proves no crash/misbehavior (break-it bullet 2, satisfied by timing as reasoned above).
10. A hand-made (non-`pipeline/`) stacked PR with a genuine conflict is flagged once per commit, naming its real base and advising rebase onto *that* branch, not "main" — never sent for an agent rebuild (existing protection preserved).
11. A stacked review-findings draft that conflicts and can't be auto-repaired gets a comment naming the real base, not "main" — stays in draft, no rebuild triggered.
12. Misuse: missing/`None`/empty `baseRefName` → `_stacked_base` returns "not stacked" without crashing, falls back to main (adversarial/malformed input).
13. Misuse: a malformed PR whose `baseRefName == headRefName` (self-referential) is never treated as stacked on itself (guards the `number != n` check is load-bearing, not dead code).
14. Regression: every existing `_requeue_conflicted_prs`/`_try_conflict_repair` test in `test_ticket_pipeline.py` still passes unmodified (confirms backward compatibility of the new optional params/fields).

## Task List

1. `lib/conflict_repair.py`: add `base_override: str | None = None` to `attempt()`; when truthy, use it instead of `where(repo)`'s base before calling `do_repair`. (Tests 1–3.)
2. `lib/ticket_pipeline.py`: add `baseRefName` to the `--json` fields in the `gh pr list` call inside `_requeue_conflicted_prs` (currently `number,title,url,body,mergeable,headRefName,headRefOid,statusCheckRollup,labels`).
3. `lib/ticket_pipeline.py`: add `_stacked_base(pr, pr_list) -> str | None` — a PR's declared base when it matches another open PR's `headRefName` here (excluding itself), else `None`. Pure function, reused from `restack.js stackLayers`'s definition. (Tests 5, 12, 13.)
4. `lib/ticket_pipeline.py`: extend `_try_conflict_repair(repo, pr, base_override=None)` to pass `base_override` through to `conflict_repair.attempt(..., base_override=base_override)`.
5. `lib/ticket_pipeline.py`: in `_requeue_conflicted_prs`, compute `stack_base = _stacked_base(pr, pr_list)` and `base_label = stack_base or "main"` per PR; pass `stack_base` into every `_try_conflict_repair` call site (review-findings, needs-reengagement, normal path).
6. `lib/ticket_pipeline.py`: in the normal path, right after the existing `ts.record_stage` call for a failed repair, add: if `stack_base` is set, log and `continue` — leave the PR/ticket untouched instead of falling into the hand-made-flag/send-back-on-main logic. (Test 7 — the core fix.)
7. `lib/ticket_pipeline.py`: replace the hardcoded `"main"` in the review-findings success/failure comments, the normal-path success comment, and the hand-made-PR flagged comment (+ its "rebase it onto main" advice) with `base_label`. Leave the `needs-reengagement` path's `ticket_policy.REPAIRED_MARKER`-based comment untouched (shared constant also used for bot-comment detection in `automated_comment()`; changing its wording risks `lib/tests/test_run_ticket.py` and streak-counting logic outside this ticket's scope — documented as an accepted, narrow limitation). (Tests 4, 10, 11.)
8. Write/extend tests per the list above in `lib/tests/test_conflict_repair.py` and `lib/tests/test_ticket_pipeline.py`, extending the existing `_pr()` helper with an optional `base_ref=None` kwarg.
9. `CONTEXT.md`: append a short addition to the existing "A conflict gets the cheap fix before any rebuild" bullet (~line 1346) noting that a stacked PR is now judged and repaired against its base PR's branch, not main, citing marvin#1700.
10. Run the full Python suite (not just the touched files) before considering this done, per the full-suites-before-hand-merge convention — this ticket's whole point is a pipeline-safety fix, so a narrow run isn't enough.