## North-star fit

**Reuse:** none applies — this ticket has no code or design surface to extend. The only existing pattern that *does* apply is the issue-tracker's own research-spike convention (`docs/agents/issue-tracker.md`, label `research-spike`): "the deliverable is an answer/scoping doc, not an implementation," matching the ticket's own footer line.

**Simplest sufficient approach:** not applicable — there is no build to simplify. Forcing one would violate north star 1 (minimise resources): spending tokens inventing an implementation plan for a ticket that asks a research question, not a build, is waste, not refinement.

**Resource cost:** writing a fabricated "What to build" section and tests for it would spend tokens to produce output nobody can act on (Watts check: a mechanism serving the system's own need to look complete, not a real task).

**Phone-OS / capability:** irrelevant to this ticket as filed — it's pre-decision research (TensorRT-LLM/vLLM vs. staying Python), not a shippable feature.

**Does it leave the user more capable?** Guessing a fake build plan would leave Gil *less* informed, not more — he'd get a plan that looks actionable but answers a question (where to switch to C++) with speculation instead of cited evidence, which is exactly what the acceptance criteria forbid ("not speculation").

## Why this can't be planned as an implementation

1. The ticket has **no "What to build" section**. A prior triage comment on this same issue says so explicitly: *"This ticket is missing: a 'What to build' section. Add those and it can be picked up."* That comment was never resolved — the issue body still has no such section.
2. Its own footer states the deliverable type: *"Research spike — the deliverable is an answer/scoping doc, not an implementation."* Acceptance criteria are research outputs (cited evidence, a write-up, a recommendation), not code behavior.
3. This matches the failure pattern already logged on the ticket: two automated attempts ("Did not reach a passing comparison after 3 iterations... Final verdict: nothing changed" / "...code review found must-fix issues") — consistent with there being no concrete code target to implement or test against, not with a fixable code defect.
4. My instructions require tests-first per the ticket's "How we'll try to break it" section — this ticket has none, because there's nothing being built.

Inventing a "What to build" section myself would be guessing at a product decision (which inference runtime, which model class, which machine) that the ticket explicitly reserves for research, not for me to assume.

## Decisions

None — there's nothing for the owner to choose yet. The missing piece is scope, not a design option, so a Decisions block would be the wrong tool here (per `docs/agents/decisions-format.md`, that section is for questions with concrete answer-options, not "please write the ticket").

## Task List

TOO_VAGUE: issue #49 has no "What to build" section (already flagged as missing by a prior triage comment on the same issue) and is explicitly labeled/footed as a research spike whose deliverable is a cited answer/write-up, not an implementation — there is no concrete code change to plan, test-first, or break down into build steps. It needs to go back to triage for a real "What to build" section (or be re-scoped as a research task routed through the `research` skill) before an implementation plan is possible.