Only the one occurrence (line 9), as expected. Now writing the plan.

## North-star fit

**Reuses:** the existing `## Adding an Entry` → Rules block in `skills/lexicon/SKILL.md` (already instructs appending "under the most relevant section heading") — this ticket extends that instruction instead of adding a new mechanism, and derives section placement from `lexicon.md` itself rather than keeping a second, hand-copied list in sync. No new file, no new tooling.

**Simplest sufficient approach:** this is a two-line text edit to one file — replace a stale hardcoded list with an instruction to read the live headings, and fix a name typo. Nothing to build, no abstraction needed.

**Resource cost:** negative — removes 4 lines of hand-kept content (`## Sections`) that had to be re-copied by hand every time `lexicon.md` grows a heading, which is itself what caused this ticket (the list already drifted, listing only "Meta"). No tokens spent beyond the edit itself; a long-run token saving since the skill no longer needs re-syncing.

**North star 4 (tool for tools):** directly serves it — the skill instance now derives from the source file instead of duplicating it, so it can't go stale again regardless of how `lexicon.md`'s sections evolve.

**More capable, not more passive:** this only affects an internal agent-authoring skill file; no end-user interaction changes. N/A for the capable-vs-passive test.

Ticket's own stated fit (North star 4) checks out against the code — confirmed above.

## Tests first

The ticket's "How we'll try to break it" section says **"Docs-only: exempt"** — no test-writing required. I checked this against the actual change: both edits are pure prose inside a Markdown skill file (an instruction string and a name fix), with no executable code path, no user input, no external dependency, and no behavior a test harness could exercise. There's nothing to misuse (no input, no API, no concurrency surface) for standard test-break categories (bad/empty/huge input, dependency failure, repeats/concurrency, wrong permissions, stale state) to apply to. I'm treating the exemption as correct rather than inventing tests against non-existent surface area.

Verification will instead be by direct inspection of the resulting file, matching each acceptance criterion literally (see Task List).

No Decisions needed — the ticket is fully specified with no open design choices.

## Task List

1. Edit `skills/lexicon/SKILL.md` line 9: change `"Shared vocabulary between Giles and Claude."` → `"Shared vocabulary between Gil and Claude."`
2. Edit `skills/lexicon/SKILL.md`: replace the entire `## Sections` block (current lines 41-47, from the `## Sections` heading through the `- Add new sections as concepts cluster into domains` line) with:
   ```
   ## Sections

   Before adding, read lexicon.md's `## ` headings and append under the closest one. New terms with no home go under **Added terms**. Glossary pointers go under **Elsewhere**.
   ```
3. Verify acceptance criteria directly against the edited file:
   - No list of section names remains under `## Sections`.
   - `grep -i giles skills/lexicon/SKILL.md` (or equivalent search) returns nothing.
   - The file still states where unclustered terms (**Added terms**) and glossary pointers (**Elsewhere**) go.
4. No changes needed to `~/.claude/lexicon.md` — its header already says "Gil" (confirmed by reading `claude-config/lexicon.md` line 1-3), matching the ticket's note that no change is needed there.