## North-star fit

- **Reuses:** nothing code-level — there is no FastMCP integration in this repo to extend (`rg -i fastmcp` outside docs returns zero hits; the only mention is a forward-reference in `best-practices/token-optimization.md:23`: "semantic cache hits via FastMCP (**once integrated**)"). The only pattern worth reusing is the research-ticket deliverable shape itself (doc/memory/ADR), per `docs/adr/0029` and the ticket's own footer: "Research spike — the deliverable is an answer/scoping doc, not an implementation."
- **Simplest sufficient approach:** not determinable yet — see below.
- **Resource cost:** guessing a scope here spends tokens on a moving target. Two prior automated attempts already burned iterations trying to force this into "a passing comparison" and failed both times (comments: "unchanged," then "regressed"). That is the predicted cost of inventing a build plan the owner didn't ask for — re-paying it a third time contradicts **research efficiency** ("research only the gaps, never re-derive settled ground") and **compounding leverage** (a plan nobody can execute compounds nothing).
- **More capable or passive:** neither — there's no concrete action to evaluate yet.

## Why this ticket can't get a concrete plan

1. **No "What to build" section.** The issue has only a "Research question" and generic research-spike acceptance criteria. A 2026-10-07 owner comment says exactly this: *"This ticket is missing: a 'What to build' section. Add those and it can be picked up."* That gap was never closed before the ticket went on hold.
2. **It's a research spike, not an implementation ticket.** Its own footer states the deliverable is an answer/scoping doc. The instructions I'm operating under ask for file-level tests-first and task-list steps for *code changes* — there's no code change implied by "compare/iterate FastMCP's storage-level and semantic caching approach from Hermes," because neither FastMCP nor that caching approach exists anywhere in this repo yet to compare against.
3. **Two automated attempts already failed trying to force it into one.** The issue's last two comments ("Did not reach a passing comparison after 3 iterations... unchanged" / "...regressed") show prior runs tried to manufacture a concrete comparison and couldn't converge — evidence the ticket doesn't currently contain enough to build or test against, not that the approach was wrong.

Manufacturing a fake 'What to build' now would repeat the same failure mode a third time.

<!-- marvin:decisions -->
### scope-47: What should "What to build" actually ask for on this research spike?
- [ ] A write-up only: survey FastMCP's storage-level + semantic caching design (public docs/source) against Hermes's existing caching code, no MARVIN code touched — output is a memory/ADR entry + recommendation.
- [ ] A write-up plus a small throwaway benchmark script (disposable, not merged into `bench/`) that measures cache-hit rate/latency on a synthetic prompt set, to ground the recommendation in numbers.
- [ ] Close as superseded: `token-optimization.md` already captures the "FastMCP once integrated" direction; no further research spend until something in MARVIN actually depends on it (i.e., park under Compounding Leverage until a real caching need appears).

## Task List

TOO_VAGUE: The issue has no 'What to build' section (flagged as missing by the owner on 2026-10-07 and never filled in), is explicitly typed as a research spike whose deliverable is a doc/answer rather than code, and references FastMCP/semantic caching that doesn't exist anywhere in this codebase to compare against or test. Two prior automated attempts already failed trying to invent a concrete "passing comparison" target. I'm not inventing a third guess — the scope-47 decision above needs an answer first.