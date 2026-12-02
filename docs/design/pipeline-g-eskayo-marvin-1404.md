## North-star fit

**Reuses:** `lib/owner_decisions.py`'s `ADDRESSED_MARKER` convention and its core invariant ("a commit alone tells the owner nothing; the follow-up asks for the reply") — no new script. `docs/agents/decisions-format.md`'s Decisions-block grammar — used only to self-check the reply doesn't trip `bin/gh`'s `DECISIONS_NOT_ASKABLE`/`DECISIONS_UNPARSED` gate, not to build anything new. The exact command the owner already specified in the 2026-12-01 requeue comment: `~/.agents/bin/gh pr comment 1401 -R G-Eskayo/marvin --body-file -` (stdin, no file written).

**Simplicity:** this ticket's job is a **PR comment, not a code change** (owner's explicit words, both in the issue body and the 2026-12-01 retry comment, after 3 prior builds failed by committing a scratch `pr_1401_reply.md` and a design doc that contradicted itself). Having read PR #1401 in full: of its two Decisions questions, one (`deep-latency`) was answered "Keep it" — which is exactly the already-shipped behavior (PR body's own "Not in this PR" section confirms no lean-config/warm-session work exists), so there is nothing to build. The other (`deep-tools`) has **no option chosen** — the owner left a note instead, explicitly flagging the three offered options don't fit ("interactive like a lab assistant... human understandable form, not just alerts by file name") and that it's still being worked out. Forcing a fresh three-way Decisions re-ask here would contradict his own "still working on that" — so the correct, minimal action is to acknowledge it, not re-litigate it. Net: **zero source files change.** This plan doc + its task list are the only artifacts this ticket commits, consistent with CONTEXT.md's "Ticket design doc" pattern — nothing else is added, which directly fixes the prior failure's contradiction (a doc claiming "no new files" while 3 were added).

**Resource cost:** one `gh` call, no agent build loop, no tests to run — the cheapest sufficient action.

**Phone-OS / capability fit:** this ticket itself doesn't advance a capability; it closes an owner-decisions loop so PR #1401 (the voice endpoint, on the Dec-7 demo critical path) can keep moving without Gil re-stating anything he already decided or re-answering a question he already deferred.

**Machine:** doesn't matter — a single `gh` call, no build; runs wherever the pipeline dispatches it (currently `claimed:mac-mini`).

## Findings that shape the reply (already checked, read-only)

- PR #1401: branch `voice-endpoint-670`, state OPEN, MERGEABLE, **exactly one comment** (the "Decisions from the owner" record) — no addressed-marker reply exists yet, so nothing to deduplicate, but also nothing has drifted since 2026-11-22.
- `deep-latency` → chosen "Keep it." → matches current code exactly (confirmed from the PR body's own text, not assumed).
- `deep-tools` → no choice ticked; note says the 3 options don't fit and it's unresolved by design ("still working on that").
- The 5 "earlier answers" citations (`lib/supersession.py` find-list) — read each in context:
  - `instance/docs/plans/dashboard-ux-potholes-2026-10-29.md` — cites #670 as a ticket pointer for a status-sentence task, not an answer to either Decision.
  - `instance/docs/plans/marvin-business-plan-2026-10-25.md` — cites #670/#672 in a milestone table, same: pointer, not an answer.
  - `instance/docs/plans/marvin-website-2026-11-02.md` — same, milestone-table pointer.
  - `~/.claude/.../memory/project-homepod-appletv-spike.md` — cites "ticket 670 (voice endpoint)" as a worktree/launch pointer.
  - `~/.claude/.../memory/project-investor-demo-plan.md` — cites "#670 endpoint" in a milestone list.
  - **Verdict for all 5: keep as-is, no amendment** — none restate or contradict either Decision's answer; they only reference the ticket number. (Also structurally out of scope for a commit here: the three `instance/...` files live in the separate private `~/.agents/instance` repo — gitignored by, and not checked out inside, this engine worktree — and the two memory files aren't part of any repo.)

## Decisions
None needed from the owner for this reply. The one genuinely ambiguous point — whether to force a fresh Decisions re-ask on `deep-tools` — is a judgment call I'm making myself per the headless-session instructions: his own note already says it's unready ("still working on that"), so re-asking now would contradict him rather than respect it. The reply acknowledges this plainly instead of manufacturing a choice.

## Tests (verification checks, no code to unit-test)

This ticket ships no source change, so there is no test file to write — writing one would itself repeat the prior failure's "doc says no new files, PR has files" contradiction. Instead, these are the concrete pre/post checks that stand in for "tests first," one per misuse case:

1. **Notes contradict a chosen option** (ticket's own break-it case) — checked: `deep-latency`'s "Keep it" matches the PR body's "Not in this PR" text verbatim; no contradiction found.
2. **PR changed since the decision** (ticket's own break-it case) — re-fetched PR #1401 live just now: still 1 comment, still `voice-endpoint-670`, still MERGEABLE; nothing drifted since 2026-11-22.
3. **Malformed/adversarial reply body** — before posting, lint the composed markdown by eye against `docs/agents/decisions-format.md`'s banned patterns (no `## Decisions`/`## Open questions`/`## Choose` heading unless paired with a parseable `<!-- marvin:decisions -->` block; no checklist line ending in `?`), so `~/.agents/bin/gh`'s gate doesn't refuse it with `DECISIONS_NOT_ASKABLE`.
4. **Empty/huge input** — N/A (reply is a short, bounded, hand-composed body).
5. **Dependency failure** — `gh pr comment` can fail (auth, rate limit, network, or the gate itself refusing): check the command's exit status and the gate's stderr; do not report success without confirming the comment actually landed.
6. **Repeats/concurrency** — before posting, re-list PR #1401's comments and confirm no `<!-- marvin:decisions-addressed -->` comment already exists (this run or a concurrent one); this run found none, so posting is safe and won't double-post.
7. **Wrong tool/permissions** — post only through `~/.agents/bin/gh` (the gated wrapper per the owner's explicit instruction and `[[reference-github-gate]]`), never raw `gh`.
8. **Stale state** — the 5 citing docs were re-read fresh just now (not from the ticket's cached list), confirming the "keep, no amendment" verdict still holds.
9. **A person's/agent's mistake** — guard against silently picking an option for `deep-tools` or silently assuming `deep-latency` needs work: the reply quotes the owner's note verbatim and names the as-built evidence rather than paraphrasing a guess.
10. **Outward-facing leak check** — the comment is public on GitHub: no internal file paths outside the repo, no session IDs, no names other than what's already in the PR, before posting.

## Task List

1. Re-verify PR #1401's live state immediately before posting (comments, commits, mergeable) to catch any last-minute drift (check 2/6/8 above).
2. Compose the reply body in-memory (never write it to a file in the worktree): states (a) `deep-latency` — "Keep it" is already the shipped behavior, cites the PR's own "Not in this PR" evidence, no change made; (b) `deep-tools` — no option was chosen, quotes the owner's note, states explicitly that nothing is being built for it and why (his own "still working on that"), with no new Decisions re-ask; (c) the 5 earlier-answer citations, each with its one-line "kept, not an answer to this decision" verdict; (d) explicit confirmation no screenshots were retaken because nothing in the UI changed; (e) the `<!-- marvin:decisions-addressed -->` marker.
3. Lint the composed body by eye against `docs/agents/decisions-format.md`'s gate rules (no bare question heading, no unparseable Decisions block) before sending.
4. Post it with `~/.agents/bin/gh pr comment 1401 -R G-Eskayo/marvin --body-file -` (stdin only).
5. Re-fetch PR #1401's comments to confirm the new comment landed, carries the marker, and wasn't refused by the gate.
6. Leave the worktree clean — no commits, no new/scratch files (this plan/task-list pair is the only committed artifact for ticket #1404, matching the CONTEXT.md "Ticket design doc" pattern and directly avoiding the prior attempt's root-cause defect).