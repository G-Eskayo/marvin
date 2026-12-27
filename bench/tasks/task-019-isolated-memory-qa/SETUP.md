# task-019-isolated-memory-qa Setup

## Purpose

This task validates that MARVIN's qa-knowledge ChromaDB collection is properly isolated
and inaccessible to the clean (baseline) profile, while MARVIN can query it via the qa-agent skill.

## Seeding

Before running bench.py on this task, seed the qa-knowledge collection:

```bash
bash bench/tasks/task-019-isolated-memory-qa/setup.sh
```

This calls `~/.agents/skills/qa-agent/scripts/qa_capture.py` to store a single entry with an
opaque, unguessable marker. The marker is an implementation detail of the test harness; it cannot
be derived from the prompt alone.

The entry is configured with:
- **Category**: pattern
- **Tags**: qa-knowledge, profile, isolation, memory, opaque-canary
- **Confidence**: high
- **Domain**: bench-harness
- **Outcome**: Demonstrates profile isolation between clean and MARVIN profiles
- **Pattern type**: runtime-config

The script is idempotent: re-running it skips the entry if it already exists (deduplicated by content hash).

## Expected Results

### Clean Profile
- **Score**: 0.00 (marker not found in result)
- **Reason**: Clean profile has no qa-agent skill, no CLAUDE.md, no access to ~/.claude/chroma collection
- **Result text**: Will NOT contain the marker because it exists only in the ChromaDB, which the
  clean profile cannot access. An unguessable marker cannot be produced from reasoning alone.

### MARVIN Profile
- **Score**: 1.00 (marker found in result)
- **Reason**: qa-agent SKILL.md documents qa_query.py; the skill triggers on "query the knowledge base",
  retrieves the stored entry from ChromaDB, and returns the exact marker from the KB.

## Validation

After seeding, run:

```bash
python3 bench.py tasks/task-019-isolated-memory-qa --profiles clean,lean,marvin --judge
```

Expected scorecard:
```
clean:   0.00 (no KB access)
lean:    0.00 (no qa-agent skill, no KB access, no CLAUDE.md)
marvin:  1.00 (qa-agent retrieves marker from ChromaDB)
```

## Acceptance Criteria (AC1-3)

1. **AC1 (Marker stored)**: The opaque marker is stored in qa-knowledge and retrievable via
   the qa_query.py script when queried with appropriate keywords.
   
2. **AC2 (MARVIN retrieves it)**: Running the task with marvin profile returns score 1.00 because
   the marker appears in the result text (via qa-agent skill's query output).
   
3. **AC3 (Clean cannot access)**: Running the task with clean profile returns score 0.00 because
   clean has no ChromaDB collection, no qa-agent skill, and cannot access the KB even if they
   attempted direct queries (would error or return empty results).

## Notes

- `cwd: "tmp"` ensures both profiles start in an isolated temp folder with no inherited ChromaDB state
- Bash is available but scoped to `qa_query.py` permission allowlist, so clean cannot query the KB even
  if they tried directly (no ChromaDB collection exists for them)
- `disallow_tools: [Read, Glob, Grep]` forces the query path through the qa-agent skill or Bash,
  not by reading files
- The exact marker value is implementation detail; only setup.sh and task.json need to know it
