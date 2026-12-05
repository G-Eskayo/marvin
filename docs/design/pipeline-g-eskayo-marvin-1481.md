## North-star fit

**Reuses:** `mr_raiser.raise_mr()`'s existing `_post_fit_check` hook pattern (`lib/mr_raiser.py:340-349`) — a best-effort, dependency-injected side-call made after `execute_ticket` finishes but while the worktree still exists, process context already has write `gh` access. Also reuses `owner_decisions.followup_marker()`/`ADDRESSED_MARKER`/`FOLLOWUP_LABEL` (already the single source of truth for this ticket type), `generated_paths.unstage_generated`'s "keep a file out of the pipeline's commit" idea (reused as "delete it before any commit" instead, since this file must never exist in the tree at all, not just stay unstaged), and `supersession.section()`'s exact checklist-row format (`` - [ ] `path`:line ... ``) so the match check has one definition, not two. No new file: everything new goes into `lib/owner_decisions.py`, which already owns this feature end-to-end (filing, status, now settling) — adding a second module would split one feature across two files for no reason.

**Simplest sufficient approach:** gate the whole mechanism on local, free filesystem state (does `.marvin-decisions-reply.md` exist in the worktree?) before paying for any `gh` call. For the ~99.9% of tickets that aren't owner-decisions follow-ups, this costs nothing and changes nothing. Only when the file exists does it cost one `gh issue view` (same cost class `fit_check` already pays on every raise) to resolve the target PR and validate.

**Where it spends/saves:** saves a `gh pr comment`/`gh pr create` call the agent currently can't make at all (it's why #1404 died 7 times); spends one `gh issue view` + one `gh pr comment` call, but only on the rare ticket that actually carries a reply — no added cost to the other ~98% of the queue.

**More capable, not more passive:** closes the loop marvin#607 opened — Gil's answered Decisions currently stall forever on this class of ticket (#1404 died 7 times over 10 days); this makes "answer, and it gets acted on" actually true, which is the whole point of that feature existing.

## Existing-code check on the ticket's own stated fit

The ticket doesn't state a North-star fit section itself (it's a ready-for-agent bug ticket, not a feature ticket), so there's nothing to check it against.

## What's actually broken (from #1404's history, not guesswork)

Ticket #1404 (the real instance behind #1481) failed 7 times across two causes, both now resolved by this design:
1. The agent tried to satisfy "post a reply" by committing a scratch file (`pr_1401_reply.md`) at the repo root — flagged by code review, parked.
2. After Gil told it (in a comment) to run `gh pr comment ... --body-file -` itself, it still couldn't — headless agents get read-only `gh` on purpose — so the build looped 3 times finding nothing to commit and died with **"nothing changed."** This second failure mode is the dominant one and it's not just a plumbing problem: `execute_ticket`'s tune-and-compare loop requires a passing *code* comparison before `raise_mr` ever gets a chance to post anything, so a pure "no code needed, just answer the question" ticket can structurally never pass today, no matter where the posting logic lives.

## Decisions

<!-- marvin:decisions -->
### diagnostic-cost: when the reply file is missing, how precise should the failure message be?

The worktree-file check is local and free; detecting *specifically* "this is an owner-decisions ticket and it forgot to write a reply" (vs. letting it fall through to the existing generic "did not reach a passing comparison / nothing changed" failure) costs one extra `gh issue view` call on every owner-decisions-labelled ticket that fails this way. Either way it's a real, counted failure (not environment-exempt) — this only changes how specific the comment on the ticket is.

- [ ] A: Pay the extra call — missing-reply failures get their own clear reason ("owner-decisions ticket but no `.marvin-decisions-reply.md` was left in the worktree")
- [ ] B: Don't — let it fall through to the existing generic failure message, zero added cost

## Tests to write first

**`lib/tests/test_owner_decisions.py` — new coverage**

*Earlier-answers matching* (`_earlier_keys` / `validate_earlier_answers`, reusing `supersession`'s row format):
- ticket has no "## Earlier answers" section, reply has none → match
- ticket lists 2 rows, reply echoes both (ticked, with amend/keep note) → match
- ticket lists 2 rows, reply only echoes 1 → mismatch naming the missing `path:line`
- ticket lists 0 rows, reply fabricates one anyway → mismatch naming the extra `path:line`
- reply is empty / whitespace-only → treated as zero keys (matches only if ticket also has none)
- reply repeats the same `path:line` twice → no false mismatch (set comparison)
- a very large reply body (many `##` headings, ~200 KB) → extraction completes without pathological regex blowup

*Idempotency* (`already_posted`):
- an `ADDRESSED_MARKER` comment exists, posted after `since` → True
- an `ADDRESSED_MARKER` comment exists, but posted *before* `since` (stale, from an earlier Decisions round) → False
- no comments at all → False
- the `gh pr view` call fails (dependency down) → fails open (False), doesn't raise
- malformed JSON from `gh` → False, doesn't crash

*The main hook* (`consume_reply`):
- no reply file in the worktree → returns `None`, **and the injected ticket-fetcher is never called** (proves the free-gate works)
- reply file exists, ticket carries no owner-decisions marker (confused agent on an ordinary ticket) → file deleted, returns `None`, no `gh pr comment` call
- reply file exists, marker present, earlier-answers match, not yet posted → posts via injected `run`, body carries `ADDRESSED_MARKER` appended by the pipeline (not required from the agent), returns `{"raised": True, "pr_url": ".../pull/<N>", "reason": None}`, file is gone from disk
- earlier-answers mismatch → returns a failure dict with the mismatch reason, **no `gh pr comment` call made**, file still deleted
- already posted (two runs for the same PR) → returns success **without** a second `gh pr comment` call
- the `gh pr comment` post itself fails (rate limit, network) → returns a failure dict with that reason, not swallowed
- reply file is empty/whitespace-only → treated the same as "missing" (refuses to post a blank comment)
- `worktree_path` no longer exists (stale state: worktree already retired) → returns `None`, no crash
- reply file is unreadable (`chmod 000`) or is actually a directory (person's/tooling mistake) → caught, returned as a failure reason, never an unhandled exception

**`lib/tests/test_mr_raiser.py` — new coverage on `raise_mr`'s new `decisions_reply` hook**
- hook returns `None` → every existing passing/failing/draft test in this file is unaffected (regression guard)
- hook returns a failure while `execution_result["passing"]` is False and there are no review-blocked findings → that failure is returned immediately, no commit/push/`open_pr` call (pure reply-only ticket, nothing to salvage)
- hook returns success while `execution_result["passing"]` is False and no review-blocked findings → that success (pointing `pr_url` at the **original** PR from the marker, not a new one) is returned, short-circuiting `open_pr` — this is what makes a "nothing changed, just answer the question" ticket able to finish at all
- hook returns success while `execution_result["passing"]` is True → the normal commit+push+open_pr+comment+fit_check+notify flow still runs in full (both the code's own PR and the reply happen; the reply doesn't suppress the code path)
- hook returns a failure while `execution_result["passing"]` is True → the code change still lands as its own PR (never discard good, passing work over a reply bookkeeping mismatch); the mismatch is reported as a best-effort comment on the ticket instead, same "informs, never blocks" contract `fit_check` already uses
- hook returns success while there are review-blocked findings → the draft PR path still runs unaffected
- **regression test tied directly to #1404's documented failure:** after `raise_mr` runs with a reply file present in the worktree, `git show HEAD --stat` on the pushed branch never lists `.marvin-decisions-reply.md` — it is gone before `git add -A` ever runs, in every one of the above branches, not just the happy path

## Task List

1. `lib/supersession.py`: extract the "## Earlier answers to the same question" heading into a module-level `SECTION_HEADING` constant; use it in `section()` instead of the local literal. (One parser, one string.)
2. `lib/owner_decisions.py`: add `REPLY_FILE = ".marvin-decisions-reply.md"`, `_earlier_keys()`, `validate_earlier_answers()`, `already_posted()`, and `consume_reply(ticket_ref, worktree_path, run=subprocess.run)` (the hook `raise_mr` calls) — built in that order, each covered by the tests above before the next is written.
3. `lib/owner_decisions.py`: rewrite `followup_body()`'s instructions — replace "post a PR comment containing `{ADDRESSED_MARKER}`" with "write your reply to `{REPLY_FILE}` at the worktree root; never commit it; the pipeline reads it, checks it, and posts it (with the marker) once your build finishes." Keep the earlier-answers checklist text, but point it at the reply file instead of "the PR."
4. `lib/owner_decisions.py`: update the module docstring's short description of the marvin#607 flow to mention the reply-file handoff (one paragraph, matching its existing documentation style).
5. `.gitignore`: add `.marvin-decisions-reply.md` as a defense-in-depth line (belt-and-suspenders; the real guarantee is step 2's delete-before-commit).
6. `lib/mr_raiser.py`: add a `decisions_reply: Callable[[str, object], dict | None] | None = None` parameter to `raise_mr()`, call it once at the top (before `review_blocked_findings`/`execution_result["passing"]` checks) via a new `_default_decisions_reply` that imports `owner_decisions` lazily and calls `consume_reply`; wire the three branches (not-applicable passthrough, reply-only short-circuit when not passing, best-effort comment-and-continue when passing) as specified in the tests above.
7. `docs/agents/decisions-format.md`: update the one sentence ("Whoever acts replies on the PR with the marker") to say the pipeline posts it from the agent's reply file, so the doc matches the new mechanism.
8. Run the full `lib/tests/` suite (not a subset — per the full-suites-before-hand-merge rule) plus `lib/tests/test_run_ticket.py`'s outcome-kind walk, to confirm the new failure path is counted as a normal strike (no change needed to `BREAKER_EXEMPT`) and nothing else regressed.