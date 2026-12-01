# ADR 0086: Worktree locks and tool coverage

**Decision date:** 2026-11-25

**Status:** Decided

## Summary

Two new mechanisms prevent silent failures in the ticket pipeline:

1. **Worktree locks** prevent concurrent modifications to the same ticket's worktree (executor vs. sweep collisions, duplicate dispatcher races)
2. **Tool coverage monitoring** surfaces which declared tools are missing on each Mac before they cause test skips

## Worktree Lock Design

### Lock placement: `.git`-based, not worktree-internal

The lock file lives at `<repo_path>/.git/marvin-worktree-locks/<branch-slug>.lock`, outside the worktree's working tree.

**Why not inside the worktree?** A file inside the worktree would show up in `git status --porcelain` and trigger the cleanup sweep's "has uncommitted edits" machinery, causing the lock file itself to mask the ticket as "needs backup" — the exact race it's guarding against.

**Why `.git`?** Keys the lock by `(repo_path, branch)` before the worktree even exists, covering both the creation race (two dispatches of the same ticket starting at the same second) and the modification race (sweep removing/backing up while executor is mid-write).

### Call sites

- **`sandbox_orchestration.execute_ticket`**: wraps the whole ticket body in `worktree_lock.acquire(repo_path, branch, who, wait_s=0)`. On lock contention, returns a non-passing result naming the holder, letting the pipeline's existing redispatch/backoff handle retry.
- **`cleanup_sweep.sweep_worktrees`**: checks `worktree_lock.holder()` before `remove_worktree`/`backup` acts; if held, downgrades to `"review"` with holder named.

The lock uses `flock(2)` on `os.open()`'d file descriptors — a live lock is released automatically by the kernel when the holding process dies, so a stale (crashed) lock is reclaimed immediately with no timeout or manual cleanup needed.

## Tool Coverage Design

### Scope: tool names only, not paths

Declares which **named tools** tests require (e.g., `@pytest.mark.requires_tool("ripgrep")`), not filesystem paths or machine-specific data.

**Why names, not paths?** A declared path like `~/.claude/organize` is data specific to this machine's setup, not a named capability. The intent is "which declared tools does this machine have/lack" — a question about installed capabilities, not filesystem organization.

**Why before tests run?** Currently, a missing tool is only discovered *after* the test fails with a skip, consuming resources and obscuring the real issue. The Health card surfaces it before any run, letting users fix their setup upfront.

### Declaration patterns recognized

- Direct decorators: `@pytest.mark.requires_tool("ripgrep")`
- Module-level assignment: `pytestmark = pytest.mark.requires_tool("node")`
- Indirection: `needs_node = pytest.mark.requires_tool("node")` bound to a name, then `@needs_node` decorator elsewhere

### Severity policy: yellow when any tool is missing

If a declared tool is missing on this Mac, the card is yellow (visibility first; a skip is tolerated infra behavior, but worth a flag). If all tools are present, the card is green. If a Mac is unreachable (SSH timeout), that Mac's card is yellow with the error.

## Implementation

Both features are **additive and low-risk**:

- Worktree lock: ~60 lines of new code, two call sites (acquire/check)
- Tool coverage: ~100 lines for the core module, registered as one tuple in `default_checks()`
- No dashboard/frontend changes required — reuses existing Health card rendering
- No new persistent service or polling; lock is checked inline, coverage runs on the existing 15-minute Health sweep cadence

## Related

- [[ADR 0033]] — Health monitoring framework
- [[ADR 0065]] — Replacement cost and disposability
- [[ADR 0074]] — Pipeline stage visibility

## Tests

Both modules include comprehensive test suites:

- `lib/tests/test_worktree_lock.py` — lock acquisition, stale lock reclamation, corruption handling, edge cases
- `lib/tests/test_tool_coverage.py` — AST scanning, indirection resolution, remote machine failures, output shape
- Integration tests in `test_sandbox_orchestration.py` and `test_cleanup_sweep.py`
- Health check registration tested in `test_health_checks.py`
