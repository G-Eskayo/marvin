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