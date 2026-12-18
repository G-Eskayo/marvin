## North-star fit

Reuses the canonical "stacked PR" definition already established three times in this codebase (CONTEXT.md:1665, `dashboard/webhook-server/restack.js`'s `stackLayers`/`heads.has(p.baseRefName)`, `dashboard/electron/main/stack_retarget.js`'s `orphanedStacks`): *a stacked PR is one whose base branch is another open PR's head branch*. I add one Python equivalent of that same check (`conflict_repair.py`, new pure function) instead of inventing a fourth definition, and I reuse `conflict_repair.where(repo)` (already the source of truth for a project's clone/base) rather than re-deriving a project's base branch.

It is the simplest sufficient fix: `conflict_repair.repair()`/`conflicted_files()` already take `base` as a parameter (ticket #1680 already made the mechanics base-agnostic) — the bug is only that the **hourly sweep's** caller (`ticket_pipeline._requeue_conflicted_prs` → `_try_conflict_repair` → `conflict_repair.attempt`) never passes anything but the hardcoded project base, so `attempt()`/`where()` silently default every PR to "main". No new subsystem is needed, just threading the right `base` through an existing call chain, plus one cheap `gh` lookup (reusing `stack_retarget.js`'s own merged-parent query shape) for the rare orphaned-base case.

Token/resource cost: one extra `gh pr list --state merged --head <branch>` call per scan, and only for PRs whose base is neither the project's own base branch nor any currently-open PR's head (i.e., essentially never for ordinary PRs, only for the rare orphaned-stack edge case). No new test infrastructure — reuses `lib/tests/test_conflict_repair.py`'s real bare-repo fixture and `lib/tests/test_ticket_pipeline.py`'s `_requeue`/`_pr` fakes.

Note on the ticket's **Files** list: it names `lib/conflict_repair.py` and `dashboard/webhook-server/merge.js`. Tracing the actual hourly scan (merge.js's own comment at line 1291 calls it "the next hourly ticket_pipeline cron tick") shows the real caller is `lib/ticket_pipeline.py::_requeue_conflicted_prs`, not anything in `merge.js`. `merge.js`'s only conflict-repair code (`restackRepair`/`CONFLICT_REPAIR_SCRIPT`) already passes an explicit base and was fixed by #1680 — it needs no change here. `ticket_pipeline.py`, not listed, is where the actual fix must go (the same kind of gap: #1680's own Files list omitted `conflict_repair.py` despite needing `restack_cli` added there). I'm treating "What to build"/acceptance criteria as authoritative over the Files hint.

This leaves the user more capable passively: it removes a failure mode (a stacked PR's work being silently rebased onto main and force-pushed, destroying a stack PRD 1676 depends on) without requiring Gil to notice and intervene.

No Decisions needed — the two judgment calls below are unambiguous given existing conventions, not open design questions:
- An orphaned base (not open, not merged) → skip silently this scan, no comment. `restack.js`'s close path already posts the explanatory comment when it closes such a PR; a second, possibly contradictory comment from the hourly sweep would confuse, not help.
- The merged-lookup `gh` call failing/erroring → treated as "not merged" → skip, never falls back to repairing onto main on an uncertain answer (matches the existing file's own "any doubt means try again next scan" philosophy, e.g. `_still_needs_sending_back`).

## Tests first

In `lib/tests/test_conflict_repair.py` (pure logic, real-repo where stated):

1. **Clean stacked PR never flagged as conflicting** (AC1) — a PR whose GitHub `mergeable` is `MERGEABLE` against its real (stacked) base is never sent to repair, even though it would conflict against `main` — regression-style check that the GitHub `mergeable` field (already base-correct) stays the sole trigger.
2. **Stacked PR's base resolves to the other open PR's head branch** — new `stacked_base(pr, open_prs)` returns the other open PR's `headRefName` when `pr["baseRefName"]` matches it.
3. **A PR targeting the project's own base branch is not treated as stacked** — `baseRefName == "main"` → not stacked.
4. **Repair of a stacked PR rebases onto its base branch, not main** (AC2, real temporary repo) — build `main` → `base-pr` branch (ahead of main) → `stacked-pr` branch off `base-pr` with a real conflicting edit against `base-pr`'s own later commit; call `cr.repair("o/r", "stacked-pr", clone, "base-pr", ...)` and assert the pushed result's ancestry contains `base-pr`'s tip (not `main`'s), matching `test_both_appending_tests_is_repaired_tested_and_pushed`'s style.
5. **Base merged while the sweep ran → falls back to main** (break-it #1) — `baseRefName` matches neither the project base nor any open PR's head, but a `gh pr list --state merged --head <branch>` lookup finds a merged PR → effective base is `main`/project base.
6. **Base closed without merging → left alone, never repaired** (break-it #2) — same orphaned shape, but the merged-lookup finds nothing → sweep must not call `conflict_repair.attempt`/`repair` at all for this PR.
7. **Three-deep stack, each PR judged against its direct base** (break-it #3) — A(base=main) ← B(base=A.head) ← C(base=B.head), all open: B resolves to A's head, C resolves to B's head (not A's).
8. **Self-reference / degenerate data** — a PR's own `headRefName` happens to equal its `baseRefName`, or it appears twice in the open-PR list — never selects itself as its own base.
9. **Cross-repository PR excluded from the "open heads" set** — a fork PR (`isCrossRepository: true`) sharing a head name with `pr["baseRefName"]` by coincidence must not be treated as a stacking target (can't push to a fork's branch).
10. **Malformed/missing data doesn't crash** — `baseRefName` missing/empty, `open_prs` containing non-dict or key-missing entries → falls back to the project base, no exception (matches existing `isinstance(p, dict)` defensiveness elsewhere in this file).
11. **The merged-lookup `gh` failing (non-zero exit, timeout, malformed JSON) is treated as "not merged" → skip**, never silently repairs onto main on an uncertain answer.
12. **A remembered failure recorded against a different base is retried, not trusted** (stale-state case the ticket's list missed) — `attempt()`'s per-PR memory (`state[key]`) is keyed only by `headRefOid` today; once `base` varies per call, a failure remembered under the wrong base (e.g. recorded before this fix, or after a restack changed the effective base) must not block a fresh attempt with the corrected base. Store `base` alongside `failed_sha` and extend `_remembered` to require it match.

In `lib/tests/test_ticket_pipeline.py` (orchestration, fakes):

13. **`_try_conflict_repair` receives the resolved base for a stacked PR**, not the project default, for all three call sites that invoke it (plain conflict, `needs-reengagement`, review-findings draft).
14. **Orphaned-closed-base PR is skipped with no `gh` repair/comment call at all** through the full `_requeue_conflicted_prs` flow.
15. **Orphaned-merged-base PR falls back to the project base** through the full flow, and is repaired/sent-back exactly as today's non-stacked path.
16. **Existing non-stacked behavior is unchanged** — rerun the existing suite's fakes (`_pr`, `_requeue`) with no `baseRefName` key present at all (today's shape) and confirm no behavior change (backward compatibility for every pre-existing test in this file).

## Task List

1. `lib/conflict_repair.py`: add `stacked_base(pr: dict, open_prs: list[dict]) -> str | None` — pure, no I/O, excludes cross-repository PRs and the PR itself from the "open heads" set.
2. `lib/conflict_repair.py`: give `attempt()` a new `base: str | None = None` keyword argument; when provided, use it instead of `where(repo)`'s default base (keep `where(repo)`'s clone either way); thread it into `do_repair(repo, head, clone, base, pr=pr)`.
3. `lib/conflict_repair.py`: extend the per-PR remembered-failure record (`state[key]`) to also store `base`, and make `_remembered()` require the stored `base` match the base being used for this attempt, so a failure recorded against the wrong base is retried.
4. `lib/ticket_pipeline.py`: add `baseRefName,isCrossRepository` to the `gh pr list --json` fields fetched in `_requeue_conflicted_prs`.
5. `lib/ticket_pipeline.py`: add a small helper (e.g. `_conflict_base(gh, repo, pr, pr_list, default_base) -> str | None`, `None` meaning "orphaned + closed unmerged, skip") that: returns the project's default base when `baseRefName` is empty/equal to it; returns `conflict_repair.stacked_base(pr, pr_list)` when that's non-`None`; otherwise does the one-shot `gh pr list --state merged --head <baseRefName> --limit 1 --json number` lookup and returns the default base if a merged PR is found, else `None`.
6. `lib/ticket_pipeline.py`: compute the project's default base once per repo via `conflict_repair.where(repo)` at the top of `_requeue_conflicted_prs`.
7. `lib/ticket_pipeline.py`: at each of the three `_try_conflict_repair(repo, pr)` call sites (plain conflict, `needs-reengagement`, review-findings draft), resolve the base via step 5's helper; `continue` (no action) when it's `None`; otherwise pass it through.
8. `lib/ticket_pipeline.py`: change `_try_conflict_repair(repo: str, pr: dict, base: str | None = None)` to pass `base=base` into `conflict_repair.attempt(...)`.
9. Update the existing `_repair()` test helper and its `fake(repo, pr)` signatures in `lib/tests/test_ticket_pipeline.py` to accept the new `base` argument (intentional signature change; all pre-existing tests must keep passing with it ignored or asserted as the project default).
10. Write and land all tests from the list above before/alongside the corresponding production change (red → green per item).
11. Run the full Python suite (not just the touched files) before considering this done, per the "full suites before a hand-merge" convention already in force on this repo.