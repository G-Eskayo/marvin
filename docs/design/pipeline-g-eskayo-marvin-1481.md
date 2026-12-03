## North-star fit

**Reuses** (no new module, no new trigger — the fix realigns an existing boundary):
- `lib/owner_decisions.py`'s `followup_marker()`, `pr_status()`/`_fresh_status()`, `fetch_pr()`, `ADDRESSED_MARKER`, `FOLLOWUP_LABEL` — the domain module that already owns "what is an owner-decisions ticket" and "has this PR been answered."
- `lib/mr_raiser.py`'s exact pattern for pipeline-authored GitHub writes: a plain `subprocess.run(["gh", "pr", "comment", ..., "--body", body])` call made from `run_ticket.py`/`mr_raiser.py` directly — never from inside a sandboxed `claude -p` session. `git commit/push`/`gh pr create` are "deliberately absent" from the executor's allowlist for exactly this reason (`sandbox_orchestration.py` comment, line ~103); this ticket extends the same wall to `gh pr comment` for owner-decisions replies.
- `lib/run_ticket.py`'s `_issue_comments()` helper shape (one `gh issue view --json`, fails closed to `None`) — mirrored by a new `_issue_body()`.
- `lib/run_ticket.py`'s `BREAKER_EXEMPT` registry (currently `env_missing`, `too_vague`) — the existing, tested place to name an outcome that must not count as a cross-ticket environment strike.
- `lib/supersession.py`'s "## Earlier answers to the same question" heading and its `_FENCE` code-block-stripping idiom — promoted to a shared constant so the same heading text is parsed, not retyped.
- `project_profile.READ_ONLY_INSPECTION_TOOLS`'s existing hard wall ("Never add a subcommand that writes... (tested)") — left untouched; this plan adds a regression test pinning it, it does not change it.

**Why this is the simplest sufficient fix:** the actual defect (confirmed by reading PR #1401 and ticket #1404's full history, including the 2026-12-01 owner comment and the parked-build findings) is that `_default_executor`'s allowlist genuinely has no `gh *comment*`/`gh *create*`/`gh *edit*` entry — by design (marvin#277/#41) — so three straight builds either committed a scratch file (wrong, flagged by review) or tried `~/.agents/bin/gh pr comment` directly and were refused. The fix is not a new service: it's (a) telling the agent to write its reply to one fixed, never-committed file in its own worktree instead of trying to post it, and (b) having `run_ticket.py`'s existing `build()`/`settle()` — which already do exactly this kind of plain, unsandboxed `gh` call for every other PR comment the pipeline posts — read that file and post it.

**A necessary consequence I'm deciding, not asking the owner about:** `sandbox_orchestration._with_real_change` (ADR 0084, #1157) fails a build as `"nothing changed"` when there's no real diff — which is exactly what happened to ticket #1404's second parked run, because the correct action for that PR's decisions was "post a reply, change no code." If `settle()` only posted the reply inside the existing `raised: True` success branch, zero-code-change owner-decisions tickets would still be unable to finish, reproducing the bug #1481 exists to close. So the reply-posting step must run independently of `raise_mr`'s pass/fail verdict, and a successfully-posted reply must count as this ticket's own success even when `outcome["raised"]` is `False`. This isn't a design preference — it's required for the acceptance criterion "a ticket closes once the posted reply is found" to actually hold in the case that caused this ticket to be filed.

**Resource cost:** at most two extra read-only `gh` calls per owner-decisions ticket settle (issue body, PR fetch) plus one write call to post — all through the existing rate-gated `bin/gh`. Zero added cost or behavior change for every other ticket (detected by the absence of the `<!-- marvin:owner-decisions ... -->` marker, a pure no-op).

**Machine:** doesn't matter which Mac (or box VM) runs `build()`; the posting call must run only in `settle()`, which `box_build.py` already always runs back on the dispatching Mac (confirmed by reading `box_build.py`'s SSH-then-`settle()`-locally flow) — never inside a box VM, which is pull-only and holds no GitHub write credential (ADR 0069). This is why *validation and posting* belong in `settle()`, and only *reading the file off disk* belongs in `build()`.

**More capable, not more passive:** this directly serves "MARVIN raises the human experience" (north star 3) and ADR 0080's I3 ("answers are acted on") — Gil's own Decisions answers get carried out and acknowledged without him having to notice a stuck ticket and manually redirect it, as he had to on 2026-12-01.

## Decisions

None needed from the owner. Every open point above (reply filename, the zero-code-change-counts-as-success call, the retry-vs-park shape for a bad reply) is an implementation-mechanics judgment within the autonomous-session mandate, not a product preference — each is justified above or in the task list, and none of them contradicts anything in CONTEXT.md or the ADRs I read (0080, 0084, 0069).

## Tests (written first)

Ticket's own break-it bullets:
1. **Reply file missing** → `settle()` ends the run as a failure with that reason, releases the claim, redispatches, and does **not** call `failure_breaker.record_failure` (exempt, like `env_missing`), while it **does** still count toward `_consecutive_failure_streak` so a 3rd consecutive miss still parks via `_park_stuck_ticket` — i.e. it never retries silently forever.
2. **Two runs for the same PR** → when the PR already carries a reply with `ADDRESSED_MARKER` since the decision comment (posted by this ticket's own prior run, or a concurrent one), the status is "already"; the run is treated as done (claim released, stage recorded passed) and `gh pr comment` is **not** called a second time.

Additional misuse cases the section didn't name:
3. Reply present but missing `ADDRESSED_MARKER` → status "invalid", same failure handling as (1), distinct reason text.
4. Reply oversized (> the ~65536-char GitHub comment limit) → status "invalid"; assert `gh pr comment` is never attempted (huge/malformed input).
5. Reply's "## Earlier answers to the same question" path-set differs from the ticket's (missing one, or inventing one not on the ticket) → status "mismatch", reason names exactly which path(s); set-equality, ignoring checkbox state and order, and ignoring a copy of the heading smuggled inside a fenced code block.
6. Ticket has no earlier-answers section at all and the reply has none either → no mismatch (empty-set case, not an error).
7. PR's current latest Decisions comment id no longer matches the ticket's `<!-- marvin:owner-decisions ... comment=N ... -->` marker (owner posted a newer round after this follow-up was filed) → status "stale"; dependency state read fresh at settle time, not trusted from dispatch time ("the PR changed since the decisions," the ticket's own text).
8. `owner_decisions.fetch_pr()` raises its API-failure exception (GitHub read fails) → treated as a failure this round, claim released, never an unhandled exception in `settle()` (fails closed — "verified, not assumed").
9. `gh pr comment` itself is refused by the gate (e.g. the reply trips `DECISIONS_NOT_ASKABLE`) → status "refused," the gate's own stderr becomes the reason (a dependency — the gate — failing).
10. The reply file is a directory or unreadable (bad permissions) in the worktree → read helper returns `None` gracefully, never raises; treated as "missing."
11. A ticket whose body carries no owner-decisions marker (the overwhelming majority of tickets) → `{"applicable": False}`; `settle()`'s behavior is byte-for-byte unchanged from today for every existing outcome shape (run the existing parametrized breaker test unmodified and confirm still green).
12. `build_only_line()` **and** `box_build.classify()`'s own separate key whitelist both carry the new `owner_decisions_reply_text` key through a box build's JSON round-trip unchanged (unicode/backticks/markdown intact) — and a regression test that the box VM side (`build()`/`--build-only`) never itself calls `gh pr comment` (box VMs are pull-only, ADR 0069); only the dispatching Mac's `settle()` posts.
13. Regression/invariant test: `project_profile.READ_ONLY_INSPECTION_TOOLS` / `_EXEC_ALLOWED_TOOLS` still contain no `gh *comment*`/`gh *create*`/`gh *edit*` entry — pins the premise that the headless agent truly cannot post GitHub state itself, so the fix can't silently regress.
14. `BREAKER_EXEMPT`'s key-set assertion test (`test_the_exemptions_are_named_with_a_reason_and_only_env_missing`) updated to include the new `owner_decisions_reply_failed` key with a >20-char reason, keeping that guard meaningful.

## Task List

1. Write `docs/design/pipeline-g-eskayo-marvin-1481.md` with this plan (repo's existing ticket-design-doc convention).
2. `lib/supersession.py`: promote the inline `"## Earlier answers to the same question"` string in `section()` to a module constant `HEADING`; no behavior change.
3. `lib/owner_decisions.py`:
   - Rename `_GitHubError` → `GitHubError` (public; update its one docstring reference and both raise sites).
   - Add `REPLY_FILENAME = ".marvin-owner-decisions-reply.md"` and `MAX_REPLY_CHARS = 60000`.
   - Add `earlier_answer_paths(body: str) -> set[str]`: strip fenced code blocks, scope to the `supersession.HEADING` section (to the next `#`/`##` heading or EOF), extract backtick-quoted path tokens from its `- [ ]`/`- [x]` lines.
   - Add `reply_mismatch(ticket_body: str, reply_body: str) -> str | None`: `None` when `earlier_answer_paths` of both sides are set-equal, else a message naming the missing/unexpected paths.
   - Update `followup_body()`'s instructional text and its `earlier_ac` bullet: tell the agent to write its full reply (including `ADDRESSED_MARKER` and, if this section is present, the same `## Earlier answers...` heading with the same paths) to `REPLY_FILENAME` in its own worktree, never commit it, never post it itself — the pipeline posts it once the build finishes.
4. `lib/run_ticket.py`:
   - Import `owner_decisions`; add `OWNER_DECISIONS_REPLY_KEY = "owner_decisions_reply_text"`.
   - Add `_read_owner_decisions_reply(worktree_path) -> str | None` (best-effort, never raises; `None` if `worktree_path` is `None` or the file is missing/unreadable/not-a-file).
   - In `build()`: right before `_drop_build_output(worktree_path, profile)`, read the reply and merge `{"owner_decisions_reply_text": reply_text}` into `outcome`.
   - Add `_issue_body(issue_number, repo) -> str | None` mirroring `_issue_comments()`.
   - Add `_owner_decisions_status(issue_number, repo, reply_text) -> dict` implementing: not-applicable when no marker; "already" when the PR's current status shows `addressed_by` in `("reply","as-built","follow-up")`; "pr_gone"/"no_decisions" when the PR or its decisions comment no longer exist; "stale" when the PR's current decisions comment id no longer matches the ticket's marker; "missing"/"invalid" (no marker, too long) /"mismatch" for a bad reply; "unknown" on a `GitHubError`; otherwise post via `subprocess.run(["gh","pr","comment", str(pr), "--repo", repo, "--body", reply_text])` and return "posted" or "refused".
   - In `settle()`, right after `findings = list(findings or [])`, call `_owner_decisions_status` and branch: statuses `{"already","posted","pr_gone","no_decisions"}` release the claim, record the stage done/passed (crediting `failure_breaker.record_success` only when `outcome["raised"]` was already true), trigger redispatch, and return — bypassing the rest of `settle()`. Statuses `{"missing","invalid","mismatch","stale","unknown","refused"}` normalize `outcome` to `{**outcome, "raised": False, "reason": detail, "owner_decisions_reply_failed": True}` and fall through into the existing failure branches unchanged.
   - In the generic failure branch, skip `_feed_breaker(...)` when `outcome.get("owner_decisions_reply_failed")`.
   - Add `"owner_decisions_reply_failed": "<why, mirroring env_missing's phrasing>"` to `BREAKER_EXEMPT`.
   - Add `"owner_decisions_reply_text"` to `build_only_line()`'s `keep` tuple.
5. `lib/box_build.py`: add `"owner_decisions_reply_text"` to `classify()`'s `clean = {k: outcome[k] for k in (...)}` whitelist (line ~306) so the key survives a box build's JSON round-trip back to the dispatching Mac.
6. Write the tests in the list above (`lib/tests/test_owner_decisions.py`, `lib/tests/test_run_ticket.py`, `lib/tests/test_box_build.py`), confirm they fail first against unmodified code, then make steps 2–5 pass.
7. Update `docs/agents/decisions-format.md`'s "After the owner answers: it is MARVIN's move" section to describe the new split (agent writes `REPLY_FILENAME`; `run_ticket.py`'s `settle()` validates and posts), replacing "Whoever acts replies on the PR with the marker."
8. Add a dated `## ...` entry to `CONTEXT.md` recording this decision, following the file's existing log convention.
9. Run the full Python suite (`MARVIN_MERGE_GATE=1 pytest -n auto`) and confirm green before raising the PR (per "full suites before a hand-merge" / main-green discipline already in force).