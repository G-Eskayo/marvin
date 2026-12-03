## North-star fit

No pattern to reuse against, because this ticket has nothing to build. Issue #50's "Research question" section ("Mixed scope: prompt-caching mechanics apply to the Claude API track... flash/paged attention apply to the self-hosted track") is scope framing, not a stated question — there is no "What to build" section at all, and its acceptance criteria are the generic research-spike boilerplate ("Open question(s) above answered", "Findings written up", "Explicit recommendation"), not anything specific to KV caching/flash/paged attention for this repo.

This is already a recorded, known state, not a new discovery:
- The owner's own comment on this issue (AI-generated at 2026-10-07 triage) says explicitly: *"This ticket is missing: a 'What to build' section. Add those and it can be picked up."*
- That is the exact convention documented in `CONTEXT.md:369` (a plan "cover[s] the ticket's 'What to build' and every acceptance criterion") and `CONTEXT.md:1697` (the triage agent's standard "missing a 'What to build' section" flag, applied to ~38 old tickets in its first pass).
- The only thing that happened since that comment is the `revisit` agent (#213) releasing the ticket from hold *because its 2026-12-01 revisit date passed* — not because anyone added the missing content. Nothing in the issue body changed.

So: north-star 1 (minimise resources) argues against inventing a concrete scope here — guessing at "the" research question and writing a plan against that guess would be throwaway work the owner didn't ask for, and would misrepresent what the ticket currently asks. North-star 3 (raises the human experience) argues for sending this back to the owner to fill in rather than quietly deciding the question for him. This isn't a build task, isn't a research question yet, and there's no self-hosted-inference or prompt-caching work elsewhere in the repo to anchor it to (no hits for "flash attention"/"paged attention" outside `ACKNOWLEDGEMENTS.md`, no `cache_read` handling in the codebase yet).

**Tests-first list:** none. The ticket has no "How we'll try to break it" section (it's a research spike with no implementation surface), and there is no "What to build" to derive break-it cases from.

**Decisions:** none to carry in a PR — this ticket needs the owner to add scope to the issue itself, not to pick from structured options in a build.

## Task List

TOO_VAGUE: issue #50 has no "What to build" section and no concrete, answerable research question — only scope framing ("prompt-caching... flash/paged attention..."). The owner's own 2026-10-07 triage comment already flags this exact gap and says "Add those and it can be picked up"; nothing has been added since, it was only released from hold because its revisit date passed. Writing an implementation task list would mean inventing the actual research question myself, which the north stars argue against (resource waste on a guessed scope) and which existing convention (`CONTEXT.md:369`, `:1697`) treats as a `needs-info`/needs-triage condition, not a buildable one. Recommend sending it back to the owner (or triage) to add a concrete "What to build"/research question before re-attempting this plan.