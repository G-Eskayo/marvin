## North-star fit

**Reuses:** the existing owner-decisions reply protocol end-to-end — `ADDRESSED_MARKER = "<!-- marvin:decisions-addressed -->"` (`lib/owner_decisions.py:49`), the Decisions format rules (`docs/agents/decisions-format.md`), and the posting path Gil named explicitly in his 2026-12-01 comment: `~/.agents/bin/gh pr comment 1401 -R G-Eskayo/marvin --body-file -` (stdin). No new file, script or abstraction is needed, and this time that claim is actually true: I verified by reading both decisions in PR #1401's current body and its one existing comment (`gh pr view 1401 --comments`) that **neither decision requires a code change**:
- `deep-latency` has exactly one ticked choice, "Keep it" — i.e. the as-built behaviour already in this PR. Nothing to build.
- `deep-tools` has zero ticked choices, only a note ("still working on that" — Gil's own words say it's unresolved). Nothing was chosen, so nothing to carry out.

**Simplest sufficient approach:** one PR comment on #1401, zero commits. This is also exactly what the last three automated attempts got wrong (they committed a scratch `pr_1401_reply.md` and a design doc that contradicted itself by adding 3 new files) — the fix here is to do *less*, not more.

**Resource cost:** minimal — no new tests, no CI run, no new files; one `gh` call plus the reads already done in this plan.

**Capable vs. passive:** the correct, disciplined move is to *not* invent an answer for the unresolved `deep-tools` note or a speculative new ticket for "lab assistant reporting" — Gil flagged it himself as still in progress. Silently guessing an option would be worse than leaving it open. This keeps MARVIN's owner-decisions loop (marvin#607) honest rather than rushing a hollow close.

A relevant finding from re-reading the PR with fresh eyes: posting via `--body-file -` (stdin) **bypasses** the automatic Decisions-format gate — `lib/decisions_check.py:58-59` explicitly skips validation when `body_file == "-"` ("it's on stdin, which belongs to gh"). So nothing will catch me if the reply's wording accidentally reads as a prose ask. I have to get the format right by hand, checked against `docs/agents/decisions-format.md` myself, not rely on the gate.

## Tests (verification checks) written/run FIRST — this is a comment-only action, so "tests" are pre-flight checks run before the one `gh` call, not unit tests in a test file

1. **Notes contradict a chosen option** (ticket's own break-it case): confirm the reply does *not* invent a choice for `deep-tools` — it has zero ticked options, so the reply states "no option chosen; note only" rather than guessing from the note's content.
2. **PR changed since the decisions were recorded** (ticket's own break-it case): re-fetch `gh pr view 1401 --comments` and the PR body immediately before posting, not relying on the copy already read in this planning pass, in case Gil edited it in the interim.
3. **Malformed/ambiguous output risk**: the reply body must not contain a heading matching `## Decisions` / `## Open questions` / `## Choose` unless paired with a valid `<!-- marvin:decisions -->` block — checked by hand against `docs/agents/decisions-format.md`, since `--body-file -` bypasses `lib/decisions_check.py`'s automatic gate (confirmed at `lib/decisions_check.py:58-59`).
4. **Repeats/retries**: this ticket has been retried 5+ times. Before posting, re-check PR #1401's comment list for an existing `<!-- marvin:decisions-addressed -->` reply so a retry never double-posts.
5. **Stale state**: confirm PR #1401 is still open (not merged/closed) immediately before posting; if closed, the reply still posts (owner_decisions.py closes the follow-up either way) but says so.
6. **Wrong permissions / wrong tool**: post only through `~/.agents/bin/gh`, never raw `gh` or a committed file (the exact cause of the 3 prior failures).
7. **Empty/huge input**: the composed comment body is non-empty and well under GitHub's comment size limit — a trivial sanity check given the short content here.
8. **Cross-reference accuracy** (ticket's "earlier answers" checklist): for each of the 5 cited docs, confirm by reading the cited line that it only references ticket `#670` by number and does **not** restate either decision's content — verified above for all five (`instance/docs/plans/dashboard-ux-potholes-2026-10-29.md` W7 last bullet, `marvin-business-plan-2026-10-25.md` §7, `marvin-website-2026-11-02.md` §4.3 Planned table, and the two memory files) — so each is "kept, no amendment" with a stated reason, not silently skipped.
9. **A person's mistake**: don't let the reply itself violate rule I2 (ADR 0080) by accidentally re-asking `deep-tools` in prose — if it needs to stay open, say so as a plain statement of fact ("still optional, unanswered"), never as a question.
10. **Dependency failure**: if `gh`/the gate itself fails or times out, the ticket must not be silently marked done — surface the failure rather than claiming the reply was posted.

## Decisions

None needed. The only candidate ambiguity — whether to file a new ticket to chase Gil's "interactive like a lab assistant" note — isn't something requiring his input right now: he already marked `deep-tools` optional and said himself it's unresolved ("we are still working on that"). Filing a new ticket for a vision he's still shaping would be scope creep, not a decision for him to make. The reply will simply acknowledge the note and leave it open.

## Task List

1. Re-fetch PR #1401's current body and comment list immediately before acting (verification check 2), confirming no `<!-- marvin:decisions-addressed -->` reply already exists (check 4) and the PR is still open (check 5).
2. Compose the reply body (not committed to any file) covering, per the issue's acceptance criteria:
   - `deep-latency`: "Keep it" is already the built behaviour in this PR (holding line + Thread fallback) — no change needed.
   - `deep-tools`: no option was chosen; the note is acknowledged as still-open/optional, not answered as a guess (checks 1, 3, 9).
   - The 5 cross-referenced docs/memories: each named with file (and line/section), stated as "kept — only cites ticket #670 by number, doesn't restate either decision's answer, no amendment needed" (check 8).
   - Screenshots: state plainly that none were retaken/pinned because this reply makes no UI or code change.
   - End with the literal marker `<!-- marvin:decisions-addressed -->`.
3. Validate the composed body by hand against `docs/agents/decisions-format.md` (check 3) before posting, since the stdin path bypasses the automatic gate.
4. Post it with `~/.agents/bin/gh pr comment 1401 -R G-Eskayo/marvin --body-file -` (stdin), committing nothing (checks 6, 7).
5. Confirm the comment landed (re-list PR #1401's comments) and that the working tree remains clean (no new/modified files) before finishing.