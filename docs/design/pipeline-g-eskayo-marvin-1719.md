I have everything needed to write the plan.

## North-star fit

**Reuses, before adding anything new:**
- `lib/accounts.py:223-240` (`_github_live`) already parses GitHub's `x-oauth-scopes` response header and already contains the comment "no workflow scope (a push touching .github/workflows fails)" — this exact detection already exists for the dashboard's health card, just never consulted by the pipeline's build path.
- `lib/ticket_policy.py:14-28` (`NEEDS_PERSON_LABELS`, `needs_person()`) and `lib/ticket_pipeline.py:188-192` (`_unclaimed_ready_tickets.eligible()`) already exclude any ticket carrying `needs-info` from future dispatch. This is the exact mechanism AC2 ("isn't re-dispatched on the retry timer") needs — no new label, no new dispatch-time diff check required.
- `lib/run_ticket.py:150-192` (`_park_stuck_ticket`) and its `too_vague` handling in `settle()` (lines 545-551) are the existing "stop retrying, hand to a person, with the cause" pattern — `TaskListTooVague` is the template for the new exception.
- `lib/auto_merge_policy.py:66-79` (`area()`) already forces `verdict: "ask"` for any path matching `config/auto_merge.json`'s `"core"` list. `.github/workflows/**` is simply missing from that list today. Adding it is a one-line config change that fully satisfies AC3 — no new merge-hold code at all.
- `lib/conflict_repair.py:288` already computes the full branch-vs-base diff (`changed`) right before its own push at line 292 — the exact point needed for break-it item 3 (workflow change arriving via rebase).

**Simplest sufficient approach:** no new detection infrastructure — a reactive/proactive scope check colocated in `gh_env.py` (which already owns "the environment for a gh call"), a new typed exception raised at the one place pushes happen (`mr_raiser._commit_and_push`), and reuse of the existing "hand to person, stop retrying" and "core path, always ask" mechanisms. The only genuinely new code is the scope probe and a small shared hand-off helper (needed at 2 real call sites: `run_ticket.py` and `ticket_pipeline.py`'s conflict-repair path — not a premature abstraction).

**Resource cost:** net negative — one definite-`False` scope check per push attempt (cached per run, not per scan), avoiding entire wasted build cycles (the ticket's own motivating incident burned hours of slot time). No new polling, no new background job.

**Phone-OS direction:** neutral — pure pipeline-reliability work.

**More capable, not more passive:** yes — it stops burning the pipeline's own build slots on a deterministic failure, and routes the one case needing Gil (token scope grant, which is an out-of-band credential action only he can perform) straight to him instead of hiding it inside a generic push-failure comment.

**Correction to the ticket's own framing:** the ticket's Decision A ("Add the `workflow` scope to the shared pipeline token") is itself an out-of-band action — refreshing `~/.claude/.gh-token`'s OAuth scope requires Gil's own browser device-flow login (confirmed already done once for his *personal* `gh` login, per `~/.claude/projects/-Users-gileskayo/memory/push-workflow-files-needs-own-login.md`, but not yet for the shared pipeline token file `gh_env.DEFAULT_TOKEN_FILE`). This PR cannot perform that refresh itself. It is called out below as a dependency, not quietly assumed.

## Decisions carried forward

`route` is already answered on the issue (A). `scope` is still open and optional; it governs only the breadth of `config/auto_merge.json`'s new core-list entry (the NEEDS_WORKFLOW_SCOPE detection itself is not a judgment call — GitHub only ever refuses pushes under `.github/workflows/`, nothing else, so that boundary is fixed by GitHub's own behavior, not by this decision). Until answered, the PR implements the narrower option.

```markdown
## Decisions
<!-- marvin:decisions -->
### scope: Which checks count as "touching CI" for the review hold? (optional)
- [ ] Only `.github/workflows/`
- [ ] Also `.github/` scripts the workflows run (`run-check.sh`, `ci-machine.sh`, `apt-install.sh`, `required-checks.json`)
```

## Tests to write first

**`lib/tests/test_gh_env.py`** (new `has_workflow_scope`):
1. `x-oauth-scopes: repo, workflow` → `True`.
2. `x-oauth-scopes: repo, read:org` (no `workflow`) → `False`.
3. No token file at all → `None` (can't determine; never crashes).
4. GitHub unreachable / timeout / malformed header → `None`, not a raised exception (fail-open: never block an otherwise-fine push you can't verify).
5. A 401/403 (revoked token) → `None`, distinguished in the reason text from "no workflow scope" (so a caller never confuses a dead token with a merely-narrow one).
6. Empty/whitespace-only header → `False` (no scopes at all means no `workflow`).

**`lib/tests/test_mr_raiser.py`** (`_commit_and_push`):
7. Diff touches `.github/workflows/ci.yml`, scope check says `False` → raises `WorkflowScopeNeeded`, not `RuntimeError`, before `git push` is even attempted (assert the fake push binary was never invoked, mirroring the existing `test_no_git_operations_happen_when_not_passing` pattern).
8. Diff touches `.github/workflows/` but scope check says `True` (or `None`, unknown) → push proceeds exactly as today.
9. Diff does **not** touch `.github/workflows/`, scope is `False` → push proceeds as today (narrow trigger: only fires when both conditions hold).
10. Diff touches `.github/workflows/`, proactive check said `True`/`None`, but the real `git push` still fails with GitHub's literal refusal text ("without workflow scope") → still raises `WorkflowScopeNeeded`, not the existing generic `RuntimeError` (belt-and-suspenders for stale/cached scope reads; keeps `test_a_failed_push_says_what_git_said` passing unchanged for every *other* kind of push failure).
11. A brand-new workflow file (`git add` of a never-before-seen path, not an edit) hits the same two checks identically (covers the ticket's first break-it bullet).
12. A push that fails for an unrelated reason (locked keychain, network) while the diff happens to touch `.github/workflows/` → stays the existing generic `RuntimeError` (the specific GitHub refusal text must actually be present, not inferred from the path alone).

**`lib/tests/test_run_ticket.py`** (`build()` / `settle()`):
13. `_commit_and_push` raises `WorkflowScopeNeeded` → `build()` returns `outcome["needs_workflow_scope"] is True`, never an unhandled-exception `reason` string.
14. `settle()` given `needs_workflow_scope` → `needs-info` added, `ready-for-agent` and `claimed:*` removed, a comment posted naming `NEEDS_WORKFLOW_SCOPE`, `_trigger_redispatch()` called, and — unlike `timed_out`/`model_unavailable`/`disk_full` — **no** retry-after marker and **no** `_feed_breaker` call (it's deterministic, not a flaky machine/service condition).
15. A ticket parked this way is then excluded by `ticket_pipeline._unclaimed_ready_tickets.eligible()` on the very next scan (reuse the existing `needs_person` label-filter test pattern) — proves AC1/AC2 end-to-end, not just the labels being set.
16. Re-dispatch after the owner removes `needs-info` and adds `ready-for-agent` by hand (the documented escape hatch `_park_stuck_ticket` already documents) works exactly as for any other parked ticket — no special-casing needed, but assert nothing in the new code blocks it.

**`lib/tests/test_conflict_repair.py`** (break-it bullet 3 — workflow change via rebase, not the original build):
17. A rebase whose resulting diff (`changed`, already computed at `conflict_repair.py:288`) touches `.github/workflows/` and scope is `False` → returns `{"outcome": "needs_workflow_scope", ...}` *before* attempting the push (never calls `_git(..., "push", ...)`).
18. Same, but scope is `True`/unknown → repairs and pushes exactly as today.
19. The real push at line 292 itself fails with GitHub's refusal text (stale scope read) → also classified as `needs_workflow_scope`, not the existing generic `"later"` outcome (which would otherwise retry forever, exactly the bug this ticket exists to fix).

**`lib/tests/test_ticket_pipeline.py`** (`_requeue_conflicted_prs` consuming the new outcome, at all three call sites — review-findings draft, needs-reengagement, and plain conflict):
20. `fix["outcome"] == "needs_workflow_scope"` → the ticket is handed to a person (`needs-info` added, `ready-for-agent`/claim removed, explanatory comment) instead of being commented as a generic unresolved conflict or silently retried next scan like `"later"`.
21. A `pinned`/`held`/already-`needs_person` ticket whose PR hits this path is left alone, same as every other branch in this function today (existing invariant, must not regress).

**`lib/tests/test_auto_merge_policy.py`** (AC3 — the merge-hold, config-only change):
22. `area(".github/workflows/ci.yml", RULES, TOP)` → `"core"` (mirrors `test_every_core_area_named_in_adr_0064_is_core`).
23. `area(".github/workflows/new-file.yml", ...)` → `"core"` too (new file, not just an edit — same break-it bullet as #11/#17, now for the merge gate).
24. A PR that touches only `.github/workflows/**` and is otherwise small/owned → `decide()` still returns `"ask"`, with a reason naming the path (not `"auto"`), confirming AC3's "never auto-merged" holds end-to-end through `decide()`, not just `area()`.
25. `config/auto_merge.json` itself is already in its own `core` list (existing rule) — this PR's own diff to that file will wait for Gil's Approve, proving the rule can't be used to quietly weaken itself (sanity-check only, not new behavior).

**Misuse the ticket's list didn't name, but north star 1 (adversarial testing) requires:**
26. `has_workflow_scope()` called when `~/.claude/.gh-token` is a directory, zero-byte, or binary garbage (mirrors `gh_env.py`'s existing `_read_token` edge cases) → `None`, never a crash.
27. Two concurrent build runs on different machines hitting the scope check at once — pure read-only GitHub call, no shared state to race; assert the function takes no lock and mutates nothing (so no new contention is introduced).
28. A ticket repeatedly re-triggering this path after the scope genuinely *is* granted (Gil completes the out-of-band token refresh) — the very next scope check call returns `True` with zero code changes needed; assert via a test that simply flips the fake header and re-calls, proving there's no stale caching anywhere in the new code.

## Task List

1. `lib/gh_env.py`: add `has_workflow_scope(token_file=None, run=run) -> bool | None` — calls `gh api -i user`, parses the `x-oauth-scopes:` header line (reusing the parsing shape from `accounts.py:234`), returns `True`/`False` on a readable answer, `None` on any failure (no token, network, rate limit, bad/missing header).
2. `lib/mr_raiser.py`: define `WorkflowScopeNeeded(RuntimeError)` next to `_commit_and_push`. In `_commit_and_push`, after `git add -A` / before `git push`: compute the branch's full diff vs its merge-base (`git diff --name-only origin/<base>...HEAD`, matching what `conflict_repair.py:288` already does), and if any path starts with `.github/workflows/` and `gh_env.has_workflow_scope() is False`, raise `WorkflowScopeNeeded` naming the file(s) — never call `git push`. If `git push` still fails and its stderr contains GitHub's literal refusal text, also raise `WorkflowScopeNeeded` instead of the existing generic `RuntimeError`.
3. `lib/run_ticket.py`: import `WorkflowScopeNeeded`; add an `except WorkflowScopeNeeded as exc:` clause in `build()` (alongside `TaskListTooVague`/`ModelRunFailed`) setting `outcome["needs_workflow_scope"] = True`.
4. New tiny module `lib/ticket_handoff.py`: extract the generic "add `needs-info`, drop `ready-for-agent` + `claimed:*`, post the hand-off comment with `HANDOFF_MARKER`, notify `needs_you`" body out of `run_ticket._park_stuck_ticket` into one function both it and `ticket_pipeline.py` can call. Update `_park_stuck_ticket` to delegate to it (behavior-preserving refactor; existing tests must keep passing unchanged).
5. `lib/run_ticket.py` `settle()`: add a `needs_workflow_scope` branch (modeled on `too_vague`, not on `timed_out`/`disk_full`: no retry marker, no `_feed_breaker`) that calls the new hand-off helper with a headline naming `NEEDS_WORKFLOW_SCOPE`.
6. `lib/conflict_repair.py`: right after `changed` is computed (line 288), add the same touches-workflows + `has_workflow_scope() is False` check; on a hit, return `{"outcome": "needs_workflow_scope", "files": [...], "reason": ...}` before the push at line 292. On that push itself still failing with GitHub's refusal text, map it to the same outcome instead of `"later"`.
7. `lib/ticket_pipeline.py` `_requeue_conflicted_prs`: at all three places currently branching on `fix["outcome"]` (review-findings draft ~line 543, needs-reengagement ~line 564, plain conflict ~line 578), add handling for `"needs_workflow_scope"` that calls `ticket_handoff`'s new function instead of the existing repaired/later/rebuild branches.
8. `config/auto_merge.json`: add `.github/workflows/**` to the `"core"` list.
9. Run the full test suite (not just the touched files) per the "full suites before a hand-merge" / "main green" rules, and update `docs/adr/` with a short ADR entry (pattern: ADR 0064's amendment style) recording that `.github/workflows/**` is core and why NEEDS_WORKFLOW_SCOPE exists as a distinct outcome.
10. In the PR body: carry the still-open `scope` Decision forward verbatim (format above); note as a plain dependency — not a silent assumption — that `~/.claude/.gh-token` itself still needs Gil to refresh it with `workflow` scope (`gh auth refresh -s workflow`, device-flow) before any real ticket exercises the "pushed normally, held for review" path end-to-end; until then, every workflow-touching ticket will correctly land in `needs-info` with `NEEDS_WORKFLOW_SCOPE`, which is the intended, safe behavior.