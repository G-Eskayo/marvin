## North-star fit

- **Existing pattern reused:** the `research` skill (`~/.agents/skills/research/SKILL.md`) — "deep research with epistemic rigor — triangulates sources, tiers confidence levels, separates facts from interpretations." This is already MARVIN's standing mechanism for exactly this job, and the ticket's own footer says so explicitly: *"Research spike — the deliverable is an answer/scoping doc, not an implementation."* No new tool or process needs building.
- **Simplest sufficient approach:** don't force a software-implementation plan onto a question-ticket. The right shape is: run the `research` skill against "Where, if anywhere, is JEPA applicable to MARVIN's architecture?", then write the findings into whichever of roadmap/ADR/memory fits, per the acceptance criteria as literally stated. Building anything more (a JEPA prototype, a new eval harness) before the research itself says that's warranted would be exactly the kind of premature machinery the Colton check warns against.
- **Resource cost:** cheap either way — one research-skill pass plus a writeup is far less than code-review-grade implementation work, and far cheaper than discovering after a build attempt that the research answer is "not applicable."
- **Capability vs. passivity:** a cited, confidence-tiered answer gives Gil a real decision point (`proceed to build` / `don't`) instead of MARVIN silently guessing either way — this is Gil staying more capable, not MARVIN taking over a judgment call that's his to make (north star 3).

## Why this isn't an implementation plan

This ticket cannot get the tests-first / task-list treatment the brief asks for, and I'm not going to fabricate one. Evidence, read directly off the ticket:

1. **No "What to build" section exists.** The ticket body is just a research question and acceptance criteria about an answer document. A prior triage pass (AI-generated comment, still on the ticket) already flagged this explicitly: *"This ticket is missing: a 'What to build' section. Add those and it can be picked up."* That section was never added.
2. **It was held, not advanced.** It sat `On hold` from 2026-10-07 to 2026-12-01 specifically because it was "untouched since 2026-08-27," tracked by #213's hold mechanism. It came back to the board only because the revisit date passed (an automated comment: *"released from hold: revisit date passed"*) — not because anyone resolved the missing-section problem. The `needs-triage` label is still on it alongside `ready-for-agent`, which is itself a sign the ticket's readiness is unresolved.
3. **The acceptance criteria aren't testable software behavior.** "Open question(s) answered with cited evidence," "findings written up," "explicit recommendation" — there's no code path here for a "how we'll try to break it" list (bad input, concurrency, dependency failure, etc.) to attach to. Inventing fake unit tests for a research question would violate the instruction not to invent a task list when the ticket is too vague.

Given that, I checked for anything already settled on JEPA inside this repo (`CONTEXT.md`, ADRs, memory) before treating this as novel research — nothing exists (confirmed by grep across the worktree and the memory store), so there's no settled ground being re-derived here; the open question really is open.

## Decisions
<!-- marvin:decisions -->
### path: How should ticket #52 proceed?
- [ ] A: Add a "What to build" section to the ticket now (define it as: "run the `research` skill on the JEPA question, write findings to roadmap/ADR/memory per the acceptance criteria"), then hand it back to the pipeline as a research-skill task rather than a code-implementation task
- [ ] B: Re-hold the ticket (research spikes with no code deliverable don't fit the pipeline's code-implementation/PR flow) and have a live session run the `research` skill on it directly instead
- [ ] C: Close the ticket as stale (originally opened 2026-08-27, held once already for inactivity) and re-open fresh only if JEPA relevance resurfaces

## Task List

TOO_VAGUE: Issue #52 has no "What to build" section — the triage bot flagged this as missing months ago and it was never added, and the ticket's own text says its deliverable is a research write-up, not an implementation. There is no concrete software unit of work to break into tests-first implementation steps without inventing one, which the brief explicitly forbids. See the Decisions section above for how to route this instead (most likely: dispatch it to the `research` skill directly, not through the code-implementation pipeline).