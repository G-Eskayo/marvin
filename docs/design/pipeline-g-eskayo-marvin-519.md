## North-star fit

- **Reuses:** the file's own existing pattern for explaining `calls:` semantics — e.g. `skills/index/SKILL.md:26` ("Check each loaded skill's `calls:` and load those too if the task needs them"). The new sentence follows that same inline-explanation style, placed right after the `retrieve.py` command block (after line 20) rather than inventing a new doc section or a separate note file.
- **Simplest sufficient approach:** one sentence, zero code or manifest changes — exactly what the ticket scopes. No abstraction, no new file, no rebuild step (the ticket explicitly says none is needed and the frontmatter value itself isn't changing, so `rebuild-manifest.py` has nothing to regenerate).
- **Resource cost:** negligible — a single-line doc edit, no build/test run needed (docs-only is exempt per the ticket's "How we'll try to break it").
- **User capability:** leaves the agent reading this skill more capable — it now understands *why* the `calls: [self-improve]` edge exists (so it won't later "fix" it as phantom, which is what caused the original mis-triaged ticket this one corrects) instead of just being handed a result.

No existing decision in `CONTEXT.md` or `docs/adr/` governs `calls:`/manifest edge semantics (checked — no hits), so nothing here contradicts a recorded decision.

## Decisions

None — the ticket is fully specified (exact sentence content, exact location, exact scope: one sentence, no other line changes). No open question to raise.

## Tests

None to write — the ticket's "How we'll try to break it" section marks this ticket "Docs-only: exempt," and there is no code change (frontmatter stays identical; only prose is added) for a test to cover.

## Task List

1. Edit `skills/index/SKILL.md`: after the `retrieve.py` command block (currently ending at line 20, right before the `--intent` explanation on line 22), insert one sentence: "The `calls: [self-improve]` edge is for the two scripts above, which live in self-improve's folder; there is no need to load self-improve's SKILL.md to use this skill."
2. Verify `calls: [self-improve]` at line 5 is unchanged, and that no other line in the file was touched (diff should show exactly one inserted line).
3. No manifest rebuild, no other file changes — ticket explicitly states none is needed.