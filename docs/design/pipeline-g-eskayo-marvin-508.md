## North-star fit

**Reuses:** the existing routing-table row format in `claude-config/CLAUDE.md` (lines 7–30) — every other row already follows "skill name | trigger condition" with multi-clause trigger text (e.g. the `architecture-review` row, line 24). No new mechanism, file, or abstraction; this is a one-line text edit. It also reuses `skills/setup-matt-pocock-skills/SKILL.md`'s own frontmatter `description` as the single source of truth for which seven skills to list, rather than inventing new wording.

**Simplest sufficient approach:** replace the row's text with exactly what the ticket specifies, which already matches the SKILL.md description word-for-word and in the same order. Nothing else needs to change.

**Cost:** negligible — a single markdown line, no runtime, no tests to run. It saves future tokens by closing a gap where a fresh-repo `diagnose`/`tdd`/`improve-codebase-architecture`/`zoom-out` invocation currently gets no textual cue to suggest `setup-matt-pocock-skills` first, which the ticket's own North-star field (5, "every machine works") already names.

**More capable, not more passive:** this only widens when the assistant *proactively suggests* running setup — it doesn't take an autonomous action on Gil's behalf. It removes a silent miss, consistent with "nothing breaks silently."

**Scope correction (ticket conflicts with a recorded decision — stating plainly rather than guessing or working around it):** the ticket's "What to build" also asks to edit `~/.claude/CLAUDE.md` and "Apply the live file on both Macs." That file is not in this repo: `CONTEXT.md`'s Code sync section records `~/.claude` as a **separate, self-hosted git repo** (bare repo on Mac Mini, reached via Tailscale/SSH — not GitHub, not `G-Eskayo/marvin`). This ticket is additionally labelled `linux-ok` + `claimed:mac-mini-2012`, i.e. a box build; ADR 0069 Amendment 2 is explicit that a box-build VM "gets the repo and the ticket, and no private memory, work rules or lexicon" — no access to `~/.claude` on either Mac exists from here, by design (the box must never reach private/synced state). `setup.sh` itself already treats this as a manual step: it refuses to overwrite an existing `~/.claude/CLAUDE.md` and tells the person to review the diff themselves. So this PR's reachable scope is `claude-config/CLAUDE.md` only; applying the template to the live `~/.claude/CLAUDE.md` on both Macs stays a manual follow-up for Gil (or a live session with access to that repo), same as it always has been — not something this box build can do, and not a real "choice" for a Decisions section.

No Decisions needed — there's no option set for the owner to pick between; it's a scope boundary already settled by ADR 0069 and the Code-sync entry in `CONTEXT.md`.

## Tests

Ticket's "How we'll try to break it" is marked **"Docs-only: exempt."** Checked against the other misuse categories anyway:
- Bad/malformed input, dependency failure, concurrency, permissions, stale state, repeats — none apply; this is a static one-line markdown edit with no runtime behavior, no inputs, no code path.
- The one real way to "break" this edit: introducing a literal `|` inside the new cell text, which would corrupt the markdown table's column count. Checked: the ticket's exact replacement text uses only backticks and commas, no pipes — safe.

No automated test file will be added (would be scope creep against an explicitly exempted, non-executable change). Verification is manual:
1. Diff shows exactly one changed line (`claude-config/CLAUDE.md:19`).
2. The seven backtick-quoted names in the new row text are checked one-for-one, same order, against `skills/setup-matt-pocock-skills/SKILL.md`'s frontmatter `description` list (`to-issues`, `to-prd`, `triage`, `diagnose`, `tdd`, `improve-codebase-architecture`, `zoom-out`).
3. Markdown table still renders (pipe count in the row unchanged at 2 internal `|`s).

## Task List

1. Edit `claude-config/CLAUDE.md` line 19: replace `| \`setup-matt-pocock-skills\` | First use in new repo. Activates: triage, to-issues, to-prd. |` with `| \`setup-matt-pocock-skills\` | Manual only (\`/setup-matt-pocock-skills\`). Suggest on first use in a new repo, before \`to-issues\`, \`to-prd\`, \`triage\`, \`diagnose\`, \`tdd\`, \`improve-codebase-architecture\` or \`zoom-out\`. |`
2. Verify no other line in `claude-config/CLAUDE.md` changed (`git diff` shows a single-line diff).
3. Verify the seven skill names in the new row match `skills/setup-matt-pocock-skills/SKILL.md`'s frontmatter `description`, same order.
4. Write the PR description noting the scope limitation above: `~/.claude/CLAUDE.md` and "apply on both Macs" are out of scope for this PR (separate self-hosted repo, unreachable from a box build per ADR 0069 Amendment 2) and remain a manual follow-up for Gil.