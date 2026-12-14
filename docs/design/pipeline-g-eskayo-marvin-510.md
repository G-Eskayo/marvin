## North-star fit

**Reuses:** a direct prose edit to one row of the Skills routing table in `claude-config/CLAUDE.md`, the exact pattern already used by prior tickets on this same table (commit `81e32f6d` "sync claude-config template ... with the rename"; `docs/design/pipeline-g-eskayo-marvin-475.md` editing `claude-config/CLAUDE.md` line 48). No new file, script, or abstraction. Also reuses `setup.sh`'s existing behavior (`setup.sh:326-333`): it refuses to overwrite an existing live `~/.claude/CLAUDE.md`, which is why "apply the live file on both Macs" is a manual step outside this diff, not code this PR writes.

**Simplicity:** the ticket supplies the exact replacement sentence verbatim. The only judgment call is scope — confirmed below — so there's nothing simpler than making the one row match reality.

**Tokens:** minimal — one line in one file, no code, no new test files; verification is two `rg` checks plus a `git diff` scope check.

**North star 4 (tool for tools):** the routing table currently tells an agent zoom-out auto-invokes on a trigger phrase, when its own `disable-model-invocation: true` frontmatter (`skills/zoom-out/SKILL.md:4`) means it never does. Fixing the row stops agents from silently expecting a fire that can't happen.

**North star 3 (human experience):** pure accuracy fix to existing guidance — doesn't remove or add automation, so it doesn't make anyone more passive.

**Machine:** this box/VM worktree only edits the repo file. Per ADR 0069 ("Code sync on the box is pull-only ... never writes to `~/.claude`"), and confirmed by this environment — `~/.claude/CLAUDE.md` doesn't even exist here — the live-file half of the ticket cannot and should not be done from this worktree. It's a Mac-side manual follow-up after merge, same as every prior CLAUDE.md-row ticket in this pipeline.

**Scope check (verified, not assumed):** `rg -l "disable-model-invocation: true" skills/*/SKILL.md` → only `skills/zoom-out/SKILL.md` and `skills/setup-matt-pocock-skills/SKILL.md`. The ticket itself defers the latter to #508 (verified: #508 is the open, separate ticket that rewrites that exact row), and that row's current text is unrelated to this ticket's edit — so AC2 is satisfied for this ticket's scope, and AC3 ("no other row changes") holds only if I leave that row alone.

No **Decisions** section needed — the ticket specifies the exact replacement text, and the only ambiguity (which other rows need the flag) is resolved by evidence already gathered, not an owner choice.

## Tests (ticket marks "How we'll try to break it" as Docs-only: exempt)

Confirmed accurate: this is a static edit to a Markdown table cell. `claude-config/CLAUDE.md` is only ever `cp`'d verbatim by `setup.sh:331` — nothing parses its rows programmatically — so there's no bad/empty/huge/malformed-input, dependency-failure, concurrency, permission, or stale-state surface to attack. Per repo convention for docs-only tickets (e.g. `docs/design/pipeline-g-eskayo-marvin-515.md`, `-472.md`, `-523.md`, `-530.md`), no pytest file is added; the acceptance criteria themselves are the checks, run as read-only commands after the edit:

1. `rg -n "disable-model-invocation: true" skills/*/SKILL.md -l` → still exactly `skills/zoom-out/SKILL.md` and `skills/setup-matt-pocock-skills/SKILL.md` (scope hasn't drifted since the ticket's 2026-11-12 verification).
2. `rg -n '^\| `zoom-out`' claude-config/CLAUDE.md` → row now starts `| \`zoom-out\` | Manual only (\`/zoom-out\`). ...`.
3. `git diff claude-config/CLAUDE.md` → exactly one line changed (AC3).
4. `git status` → no other file touched (confirms the live-file half is correctly left out of this diff).

## Task List

1. Edit `claude-config/CLAUDE.md` line 13: replace `| \`zoom-out\` | Unfamiliar with code area, need higher-level architectural map |` with `| \`zoom-out\` | Manual only (\`/zoom-out\`). Suggest when unfamiliar with a code area or a higher-level map is needed. |`.
2. Re-run `rg -l "disable-model-invocation: true" skills/*/SKILL.md` to reconfirm only zoom-out and setup-matt-pocock-skills match, and leave the setup-matt-pocock-skills row untouched (deferred to #508) so AC3 holds.
3. `git diff claude-config/CLAUDE.md` to confirm the diff is exactly that one line.
4. Call out in the PR description that the live `~/.claude/CLAUDE.md` on both Macs still needs this same one-line edit applied by hand post-merge — `setup.sh` won't overwrite an existing live file, and this box build never writes to `~/.claude` (ADR 0069), so it's not part of this diff.
5. No test files added or changed — ticket's "Docs-only: exempt" applies; the checks in the Tests section above are the verification.