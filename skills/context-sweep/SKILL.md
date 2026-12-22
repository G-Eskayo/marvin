---
name: context-sweep
description: Quarterly background sweep of the context database (CONTEXT.md, docs/, memory/) for contradictions, redundancy, and QA gaps. Not user-triggered; points to architecture-review's entry format for suggestions.
tags: [intent:optimize, intent:review, intent:meta, type:skill]
---

# Context Sweep

Automated quarterly sweep of the context database for contradictions, redundancy, and QA gaps.

**Never implements — only discovers and queues suggestions via the same process as `architecture-review`.**

## Scope

Reviews the full context surface under:
- `~/.agents/CONTEXT.md` — the glossary and system design
- `~/.agents/docs/` — plans, design docs, ADRs
- `~/.agents/instance/docs/` — instance-specific design
- `~/.claude/` — global CLAUDE.md, lexicon, handoffs
- User's synced memory directory (via `host_os.memory_dir()`)

## Checks

For each file or document, ask:
- **Contradictions**: do two docs state conflicting facts, goals, or decisions about the same thing?
- **Redundancy**: is the same information repeated in multiple places without linking them?
- **QA gaps**: are there dangling references, broken links, out-of-date examples, or assertions never verified?
- **Staleness**: does a memo refer to a "current" state that has changed?

The sweep chunks this work so each run is bounded and fast (no timeout risk), cycling through the full context over time.

## Suggestion Format

Suggestions queue using the **exact entry format from `architecture-review`** (see `~/.agents/skills/architecture-review/SKILL.md`):

```
## [Title]
**Priority**: [1-10]
**Status**: pending
**Impact**: [contradiction | redundancy | qa-gap]
**Effort**: [low | medium | high]
**Why**: [one line]
**What**: [exact change]
**How**:
- step 1
```

A finding passes the bar when it represents actionable knowledge-base work, not noise. Skip observations about code (that's `architecture-review`'s scope) unless they're context-layer problems.
