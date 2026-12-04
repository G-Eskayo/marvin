## North-star fit

**Reuses before adding anything:** the whole job is the already-documented owner-decisions reply loop — `docs/agents/decisions-format.md` ("After the owner answers: it is MARVIN's move", `lib/owner_decisions.py`, `ADDRESSED_MARKER = "<!-- marvin:decisions-addressed -->"`) plus the issue-tracker's existing consumer rule (`docs/agents/issue-tracker.md`: "Write markdown bodies to a temp file / stdin and pass `--body-file`; never `--body "..."`"). Gil's 2026-12-01 requeue comment on #1404 names the exact command to reuse: `~/.agents/bin/gh pr comment 1401 -R G-Eskayo/marvin --body-file -` via stdin — the GitHub gate pattern (`reference-github-gate` memory). No new script, file, or abstraction is needed; the last three automated attempts failed specifically *because* they invented one (a committed `pr_1401_reply.md`), which is the thing to not repeat.

**Why this is the simplest sufficient approach:** verified against the live PR body and comment thread, not the ticket's paraphrase:
- `deep-latency` has exactly one ticked option: "Keep it." That's already the shipped design (the PR's own "Streaming" section already describes the holding line + Thread fallback) — nothing to carry out, just confirm in the reply.
- `deep-tools` has **no** ticked option, only a note. There is no "chosen option" to carry out for it. I grepped memory (`~/.claude/projects/-Users-gileskayo/memory/`) and `~/.agents/docs`/`instance/docs` for "lab assistant" / "human understandable" / "alerts by file name" — no hits, confirming this is genuinely new, not-yet-decided territory, consistent with Gil's own "we are still working on that." Per `docs/agents/decisions-format.md`: "Don't answer the questions yourself, and don't pre-tick a box unless it records an answer the owner already gave." So this stays open and optional; the reply acknowledges the note without inventing an option or a new Decisions block.
- PR #1401's `updatedAt` (2026-11-22T19:59:19Z) exactly matches the Decisions-submission timestamp and its last commit is from 2026-11-21 — the PR has **not** changed since the decisions were recorded, so the "PR changed since decisions" break-it case is already checked and clear.
- I read all five "earlier answers" files in full (not just grepped): `dashboard-ux-potholes-2026-10-29.md:487`, `marvin-business-plan-2026-10-25.md:53`, `marvin-website-2026-11-02.md:226`, `project-homepod-appletv-spike.md`, `project-investor-demo-plan.md`. All five cite ticket #670 **by relation only** (scope/cross-reference to "the voice endpoint"), none restate or answer the `deep-tools`/`deep-latency` question ids. None need an "Amendment" — each is kept, with that one-line reason, per the ticket's own fallback ("keep it and say why").
- Net result: **no code change belongs to this ticket.** It is a single `gh pr comment` call. This matches Gil's own diagnosis of why the prior 3 builds failed and is the cheapest possible correct action — spends no tokens on invented files, writes nothing to the tree.

**Tokens:** minimal — one read-verification pass (done above) and one `gh` call. No build, no tests to run, no files touched.

**User capability:** this closes a loop that's been stuck on MARVIN for 9 days (since 2026-11-22) across three failed auto-builds; it leaves Gil with an answered record on his PR instead of silently-stuck state, and defers the one genuinely open question (`deep-tools`) back to him explicitly rather than guessing — more capable, not more passive.

**Machine:** none needed beyond the `gh` call itself (no build/test execution), run from this worktree.

## No Decisions section needed

Everything actionable in #1404 is unambiguous given what's on PR #1401 right now (confirmed above, not assumed): one decision already fully answered and requiring no action, one decision deliberately left open by the owner himself with an explanatory note, and five docs that all check out as "keep, no restatement." There is nothing here that needs the owner to choose again, so no Decisions block is included.

## Tests first (the ticket's "How we'll try to break it" cases, as pre-flight checks — this is a comment-only operation, not new application code, so there is no code path to unit-test; each case below is a verification already run and recorded, to be re-confirmed immediately before posting)

1. **"The notes contradict a chosen option: say so in the reply instead of guessing."** → Checked: issue #1404's quoted note matches PR #1401's `deep-tools` note verbatim (both say "I want it to be interactive like a lab assistant... human understanable form... still working on that"). No contradiction. Re-verify this diff is still nil immediately before posting (re-fetch the PR comment, diff against what's quoted here).
2. **"The PR changed since the decisions: re-read it before acting."** → Checked: `updatedAt` == decisions timestamp, last commit predates it. Re-run `gh pr view 1401 --repo G-Eskayo/marvin --json updatedAt,headRefName` immediately before posting to catch a late change.
3. **Misuse case not explicitly in the ticket — a reply that's itself unstructured prose where a Decision is implied:** the reply must not phrase the still-open `deep-tools` question as a bare question; it states plainly that it stays open/optional and unanswered, with no "A or B?" phrasing, satisfying `bin/gh`'s `DECISIONS_NOT_ASKABLE`/`DECISIONS_UNPARSED` gate (it isn't asking, so no `<!-- marvin:decisions -->` block is needed or added).
4. **Misuse case — stale/duplicate marker:** confirmed via `gh pr view 1401 --comments` that no `<!-- marvin:decisions-addressed -->` reply exists yet on this PR (only the original "Decisions from the owner" record comment). Re-check immediately before posting to avoid a double reply from a concurrent run.
5. **Misuse case — wrong repo/number/stdin injection:** use `gh pr comment 1401 -R G-Eskayo/marvin --body-file -` exactly, piping a literal heredoc/file content via stdin (never shell-interpolating the body string), per `docs/agents/issue-tracker.md`'s consumer rule — this is what the prior attempts got wrong by committing a file instead.
6. **Misuse case — ticket #1404 body's own checklist items left stale:** not applicable to edit directly (the ticket self-closes per its filing note once PR #1401 is addressed or closed); no action needed there beyond the PR reply.

## Task List

1. Compose the reply body (in memory/stdin, never written to a repo file) covering:
   - `deep-latency`: confirm "Keep it" needs no code change — the holding line + Thread fallback is already in the merged PR as built.
   - `deep-tools`: acknowledge the note; state it stays open/optional/unanswered since no option was chosen and nothing should be guessed; no new Decisions block (none needed per the above).
   - Each of the five "earlier answers" files, one line each: kept, not amended, with the one-line reason (cites #670 by relation only, doesn't restate either decision's content).
   - Screenshots: state plainly that PR #1401 has no UI screenshots (backend API, no screen) so none needed retaking/pinning.
   - End with the literal marker `<!-- marvin:decisions-addressed -->`.
2. Re-run the two pre-flight checks (tests #1 and #2 above) immediately before posting, to catch any change since this plan was written.
3. Post it: `~/.agents/bin/gh pr comment 1401 -R G-Eskayo/marvin --body-file -` with the composed body piped via stdin. No `git add`/`commit` of any kind — this ticket makes zero repository changes.
4. Verify the comment landed (`gh pr view 1401 --repo G-Eskayo/marvin --comments`, confirm the marker is present) and leave the worktree clean (`git status` — nothing to commit).