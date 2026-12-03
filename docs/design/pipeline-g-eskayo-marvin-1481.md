## North-star fit

**Reuses** (no new module, no new trigger, no sandbox/permission change):
- `lib/run_ticket.py`'s existing `build()`/`settle()` split, which ADR 0069 ("Kali node pulls code, pushes only reviewed branches," Amendment 2) already establishes as *the* place where a privileged GitHub write happens: a box build runs only `build()` inside a credential-less VM, and "the Mac settles the outcome with run_ticket's settle half, **as for any run**." Posting the owner-decisions reply belongs in `settle()` for exactly this reason — it's the one place in the pipeline that always runs with real `gh` write access, on the dispatching Mac, never inside a sandboxed/box VM.
- `lib/mr_raiser.py`'s pattern for every other PR comment the pipeline posts: a plain `subprocess.run(["gh", "pr", "comment", ...])` call made from pipeline glue, never from inside `_default_executor`'s sandboxed `claude -p` session. Confirmed by reading `lib/project_profile.py:715` (`READ_ONLY_INSPECTION_TOOLS`) — the executor's allowlist has `gh issue view/list`, `gh pr view/list/diff/checks`, never `comment`/`create`/`edit`. This ticket extends the same wall; it needs no change there, since `Write`/`Edit` on the worktree itself are already allowed (only `~/.agents/**` is blocked).
- `lib/owner_decisions.py`: `followup_marker()`, `ADDRESSED_MARKER`, `FOLLOWUP_LABEL`, `fetch_pr()`, `_login`/`_ts` — the module that already owns "what is an owner-decisions ticket" and "has this PR been answered." Extended in place, not duplicated.
- `lib/supersession.py`'s `"## Earlier answers to the same question"` heading and its `_FENCE` code-block-stripping idiom — promoted to a module constant (`HEADING`) and reused by the new validator, not retyped.
- `lib/run_ticket.py`'s `_issue_comments()` shape (one `gh issue view --json`, fails closed) — mirrored by a new, minimal `_ticket_body()`.
- `lib/run_ticket.py`'s `BREAKER_EXEMPT` registry — the existing, tested place to name an outcome whose strike doesn't mean the pipeline's *environment* is broken.

**Why this is the simplest sufficient fix:** the defect (confirmed against PR #1401/ticket #1404's history, and a stale uncommitted WIP attempt at this exact ticket found backed up in this worktree under `1c34bae5`, "leftover edits from pipeline-g-eskayo-marvin-1481") is that the headless executor has no `gh *comment*` in its allowlist, by design. The fix is not a new service: the agent writes its reply to one fixed, never-committed file in its own worktree instead of trying to post it, and `run_ticket.py`'s existing build/settle split — which already makes exactly this kind of plain `gh` call for every other PR comment — reads that file and posts it.

**A correction I'm carrying from that abandoned attempt, not re-discovering by luck:** `sandbox_orchestration._with_real_change` (ADR 0084, #1157) can fail a build as "nothing changed" when the only correct action is "post a reply, change no code" — exactly ticket #1404's second parked run. So the reply-posting step must run and can succeed **independently of `raise_mr`'s pass/fail verdict**; a successfully-posted reply must close the ticket even when `outcome["raised"]` is `False`. I read that WIP's diff in full before writing this plan — it has the right shape but **two real defects I'm fixing, not repeating**: (a) it fetched the ticket body unconditionally for every failing ticket in the entire pipeline (`if reply_text or not outcome.get("raised")`), not only owner-decisions ones — wasteful and almost certainly what tanked its "mixed verdict" by adding an unaccounted-for `gh` call to paths unrelated to this ticket; (b) it fetched the ticket body a second time inside its own validation helper, duplicating the first read, and reached into `owner_decisions._fresh_status` (a private function) from another module. My design fetches the ticket body **exactly once**, only on the path where `execute_ticket` actually ran to completion (never on the `env_missing`/`timed_out`/`model_unavailable`/`too_vague` short-circuits, which return before reaching it), and threads the parsed marker plus the ticket's own earlier-answers target set through `outcome` so `settle()` needs no further body re-reads — only `owner_decisions.post_reply()`'s own `fetch_pr` (which is needed regardless, to dedupe).

**Resource cost:** one extra read-only `gh issue view --json body` call per ticket build that reaches `raise_mr` (success, draft, or plain failure) — the same cost class as `mr_raiser._ticket_title()`'s existing unconditional call for every PR-raising ticket. I considered threading ticket labels through `ticket_pipeline.py`'s dispatch command instead (zero extra calls), but that touches the dispatcher and its own tests for a saving that only matters at a much larger ticket volume than this pipeline runs; rejected as not the simplest sufficient fix. Zero added cost for the ~99% of tickets that don't match: the marker lookup returns `None` and nothing else fires (verified against `lib/tests/conftest.py`'s autouse fake-`gh`, which fails fast and local, never hitting the network, so this is safe under the existing test suite too).

**Machine:** doesn't matter which Mac or box VM runs `build()` (file-reading only); the `gh pr comment` write happens only in `settle()`, which `box_build.py` always runs back on the dispatching Mac.

**More capable, not more passive:** serves north star 3 directly — Gil's own Decisions answers get carried out and acknowledged without him noticing a stuck ticket and redirecting it by hand, which is what happened on 2026-12-01.

## Decisions

None needed from the owner. The remaining choices (reply filename, refuse-vs-truncate on an oversized reply, which breaker bucket a bad reply falls into) are implementation mechanics within the autonomous-session mandate, justified above/below, and none contradicts CONTEXT.md or ADRs 0069/0080/0084.

## Tests (written first)

Ticket's own bullets:
1. **Reply file missing** → `settle()` rewrites the outcome to a failure naming the file, releases the claim via the existing generic-failure branch, and **does not** call `failure_breaker.record_failure` (new `BREAKER_EXEMPT["decisions_reply_failed"]`, mirroring `env_missing`), but **does** still count toward `_consecutive_failure_streak`, so a 3rd consecutive miss still parks.
2. **Two runs for the same PR** → `owner_decisions.post_reply()` finds the existing `ADDRESSED_MARKER` comment (posted by this ticket's own earlier run, or a race) and returns `"already posted"`; `gh pr comment` is not called a second time; the ticket is still released as done.

Additional misuse the section didn't name:
3. Reply present but its "## Earlier answers to the same question" target set (`path`:line pairs) differs from the ticket's own (missing one, or inventing one) → failure, reason names exactly which targets, via a pure set-comparison helper (no GitHub call needed to detect this).
4. Ticket has no earlier-answers section and the reply has none either → no mismatch (empty-set case).
5. Reply oversized (> `MAX_REPLY_CHARS`) → refused as a failure before any `gh` call is made, not silently truncated.
6. Reply is empty / whitespace-only → treated the same as "missing."
7. `owner_decisions.fetch_pr()` raises `GitHubError` (API failure) → `post_reply` returns `"failed: ..."`, settle treats it as a normal retryable failure, never an unhandled exception.
8. `gh pr comment` itself is refused (non-zero exit, e.g. the `bin/gh` Decisions gate) → `"failed: ..."`, same retryable-failure handling.
9. Target PR no longer exists (`fetch_pr` returns `None`) → treated as "done" (nothing left to do, release the claim), not endlessly retried.
10. A ticket with no owner-decisions marker (the overwhelming majority) → `build()`/`settle()` behavior is byte-for-byte unchanged; run the existing parametrized breaker test (`test_every_non_success_outcome_feeds_the_breaker_unless_it_is_a_named_exception`) unmodified-in-intent and green.
11. `build_only_line()` **and** `box_build.classify()`'s separate key allowlist both carry `decisions_marker`/`decisions_reply`/`decisions_earlier_targets` through a box build's JSON round-trip unchanged (unicode/backticks intact).
12. `BREAKER_EXEMPT`'s key-set assertion test updated to include `decisions_reply_failed` with a >20-char reason; a new `_outcome_kinds()` entry exercises it the same rigorous way as `env_missing`/`too_vague`.
13. Concurrency/stale-state: the reply's own `since` is compared against the PR's *current* owner-decisions comment via `post_reply`'s fresh `fetch_pr` read (not trusted from dispatch time), so a newer round of Decisions posted after this follow-up was filed is read fresh.
14. Worktree missing/unreadable reply path (directory instead of file, bad permissions) → `_take_decisions_reply` returns `None` gracefully, never raises; treated as "missing."
15. The existing `_quiet_run`-style tests that monkeypatch `subprocess.run` to return `None` globally must still pass unmodified — confirms the new `_ticket_body()` helper fails closed (returns `""`) on that exact mocking shape, not an `AttributeError`.

## Task List

1. `lib/supersession.py`: promote the inline `"## Earlier answers to the same question"` string in `section()` to a module constant `HEADING`. No behavior change.
2. `lib/owner_decisions.py`:
   - Rename `_GitHubError` → `GitHubError` (public; update both raise sites, the one `except` in `sync()`, and existing tests).
   - Add `REPLY_FILENAME = ".marvin-decisions-reply.md"` and `MAX_REPLY_CHARS = 60000`.
   - Add `earlier_targets(text: str) -> frozenset[tuple[str, int]]`: strip fenced code blocks, scope to the `HEADING` section (to the next `#`/`##` heading or EOF), extract `` `path`:line `` pairs from its checklist lines.
   - Add `mismatch_detail(want: frozenset, got: frozenset) -> str | None`: pure set comparison, names what's missing/unexpected.
   - Add `post_reply(repo, pr_number, reply_text, since, run=subprocess.run) -> str`: dedupes against an existing `ADDRESSED_MARKER` comment since `since` (idempotent across retries/races), otherwise posts `reply_text + ADDRESSED_MARKER`; returns `"already posted"`, `"skipped: PR no longer exists"`, `"posted"`, or `"failed: ..."`.
   - Update `followup_body()`'s instructional text and `earlier_ac`: tell the agent to write its full reply (answers, what changed, screenshot note, and — if `earlier_section` is present — the same `path`:line targets) to `REPLY_FILENAME` in its worktree; never commit it, never post it, never write `ADDRESSED_MARKER` itself.
3. `lib/run_ticket.py`:
   - Import `owner_decisions`.
   - Add `_ticket_body(issue_number, repo=REPO) -> str` (mirrors `_issue_comments()`; fails closed to `""`).
   - Add `_take_decisions_reply(worktree_path) -> str | None` (best-effort read-then-delete; `None` on any failure).
   - In `build()`, right after `worktree_path = result.get("worktree_path")` (before `raise_mr` is called, so the file is gone before `_commit_and_push`'s `git add -A`): look up `owner_decisions.followup_marker(_ticket_body(issue_number, repo))`; if present, call `_take_decisions_reply(worktree_path)`. After `outcome = raise_mr(...)` returns, if a marker was found, merge `{"decisions_marker": marker, "decisions_reply": reply_text, "decisions_earlier_targets": sorted(owner_decisions.earlier_targets(ticket_body))}` into `outcome`.
   - Add `_decisions_reply_outcome(issue_number, outcome, repo) -> dict` returning `{"status": "done"|"failed", "detail": ...}`: empty/oversized reply or a target-set mismatch → `"failed"` with the reason, no GitHub call; otherwise calls `owner_decisions.post_reply(...)` and maps its result.
   - In `settle()`, right after `findings = list(findings or [])`: when `outcome.get("decisions_marker")` and not `outcome.get("draft")`, call `_decisions_reply_outcome`. On `"done"`: release the claim, record the stage `done`/`passed`, credit `failure_breaker.record_success` only if `outcome.get("raised")` was already true, trigger redispatch, and return — bypassing the rest of `settle()` (this is what lets a zero-code-change reply-only ticket close). On `"failed"`: rewrite `outcome` to `{**outcome, "raised": False, "pr_url": None, "reason": detail, "decisions_reply_failed": True}` and fall through into the existing failure branches unchanged.
   - In the generic failure branch, skip `_feed_breaker(...)` when `outcome.get("decisions_reply_failed")`.
   - Add `"decisions_reply_failed": "a bad or missing owner-decisions reply is retried on its own streak, not a sign the pipeline's environment is broken"` to `BREAKER_EXEMPT`.
   - Add `"decisions_marker"`, `"decisions_reply"`, `"decisions_earlier_targets"` to `build_only_line()`'s `keep` tuple.
4. `lib/box_build.py`: add the same three keys to `classify()`'s `clean = {k: outcome[k] for k in (...)}` whitelist (~line 306) so they survive a box build's JSON round-trip.
5. Write the tests listed above in `lib/tests/test_owner_decisions.py`, `lib/tests/test_run_ticket.py`, `lib/tests/test_box_build.py`; confirm each fails against unmodified code first, then make steps 1–4 pass.
6. Update `docs/agents/decisions-format.md`'s "After the owner answers: it is MARVIN's move" section: replace "Whoever acts replies on the PR with the marker" with the file-then-pipeline-posts flow, naming `REPLY_FILENAME` and `lib/run_ticket.py`'s `settle()`.
7. Add a dated entry to `CONTEXT.md` recording this decision, following the file's existing log convention, linking marvin#1481.
8. Run the full Python suite (`MARVIN_MERGE_GATE=1 pytest -n auto`) and confirm green before raising the PR.