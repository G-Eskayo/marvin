## North-star fit

**Reuses before adding anything new:**
- **Locking mechanism**: `code_sync.py`'s `_run_lock()` (lib/code_sync.py:1027-1052) — flock on an `os.open`'d fd, non-blocking with a bounded poll-and-retry loop, lock released automatically by the kernel when the holding process dies ("An flock belongs to the open fd, so a killed run never leaves a lock behind, only the file"). Same mechanism is already used independently in `peer_care.py:444-447` and `cleanup_sweep.py:806-808` (its own single-flight sweep lock). I'm extending this proven pattern with named content (pid/ticket/start-time), not inventing a new one.
- **Per-Mac reporting shape**: `stale_relay.py`'s `week()` (local reading) → `_remote(host)` (fixed SSH command, no data reaches the shell) → `everywhere(macs=None, remote=_remote, local=None)` (local Mac + every other registered Mac via `purpose_metrics._macs()`, unreachable = "unknown" never a crash or a 0) → `row(per)` (one Vitals-shaped dict). I'll copy this exact four-function shape for tool coverage.
- **Declaration discovery**: `test_tool_requirements.py`'s `_marked()` (lib/tests/test_tool_requirements.py:94-98) already walks a test file's AST and does `ast.unparse(decorator)` to read a `requires_tool` marker without executing anything. I extend this technique repo-wide instead of writing a new parser.
- **Card registration**: `health_checks.py`'s `default_checks()` (lib/health_checks.py:1902-1942) is a flat list of `(id, label, check_fn, budget)` tuples that `run_all()`/the dashboard already renders with zero frontend change required. Adding one tuple is the entire integration surface — I confirmed there is no separate dashboard-side renderer to touch.
- **Existing INFRA message wording**: `tool_requirements._infra()` ("INFRA: this machine is missing X") is reused verbatim for consistency between a test's skip reason and the Health card's text.

**Why simplest sufficient:** Both pieces are additive — a new ~60-line lock module plus two call sites, and a new ~80-line coverage module plus one registry tuple. No dashboard/frontend code changes, no new persistent service, no polling (per the lexicon's trigger-based default — the lock is checked inline at the moment of action; the coverage card runs on the existing 15-minute Health sweep cadence, not a new clock).

**Where it spends/saves:** Spends a handful of `shutil.which` calls and one AST walk over `test_*.py` files per Health sweep (cheap, local, no network beyond the existing per-Mac SSH round-trip other cross-machine checks already make). Saves recurring collisions like #761's (a sweep backing up or removing a worktree an executor is still mid-write in) and saves the time lost diagnosing "why did this Mac's tests silently skip" by surfacing it before a run, not after.

**More capable, not more passive:** Yes — a missing tool or a worktree collision currently surfaces only as a confusing test failure or lost work after the fact; this makes both visible before they bite, which is squarely what a Health card is for.

**Correction to the ticket's self-stated history:** the ticket cites "(#761: a sweep helper and the #761 helper worked in the same worktree at once.)" — issue #761 on GitHub is actually the unrelated "MR Review merge motion" mock-up ticket. The real collision risk is accurately described in `cleanup_sweep.py`'s own docstring (lines 32-35: "on 2026-10-24 all 43 pipeline worktrees... were in that state") and its `_cwds_in_use()` best-effort lsof guard (lib/cleanup_sweep.py:118-136), which only catches a process whose *cwd* is sampled inside the worktree at that instant — a race the ticket's own "two helpers starting in the same second" attack describes exactly. I'll keep `_cwds_in_use()` as-is (it also protects an interactive shell that holds no lock) and add the lock as the complementary, race-free guard specifically between the ticket executor and the sweep.

## Design

### 1. Worktree lock — `lib/worktree_lock.py` (new)

Lock file lives at `<repo_path>/.git/marvin-worktree-locks/<branch-slug>.lock` — **in the main checkout's `.git`, not inside the worktree's working tree.** This is deliberate, not a literal reading of "in each worktree": a file inside the worktree would show up in `git status --porcelain` and get the worktree flagged as "has uncommitted edits" by `cleanup_sweep.decide_worktree`, i.e. the lock would itself trigger the exact backup/review machinery it's meant to prevent racing with. Keying by `(repo_path, branch)` rather than the worktree's own `.git`-dir (which `code_sync.py` uses but which only resolves once the worktree already exists) also lets the SAME lock be taken *before* `git worktree add` runs, covering the "two dispatches of the same ticket racing on creation" case, not just post-creation edits.

```python
def acquire(repo_path, branch, who: dict, wait_s: float = 0.0) -> contextmanager yielding (held: bool, holder: dict|None)
def holder(repo_path, branch) -> dict | None   # read-only peek; re-checks flock-ability so a dead holder's stale content never reads as "held"
```

`who` = `{"pid": os.getpid(), "ticket": ticket_ref, "helper": "ticket-executor"|"cleanup-sweep", "host": machine_profile.registry_id()}`; `started_at` is stamped at acquire time. Content is written only after the flock succeeds, so content and liveness can never disagree. A corrupt/empty file is tolerated (never raises) and read back as `{"unparseable": True, "raw": "..."}`.

**Call sites:**
- `sandbox_orchestration.execute_ticket` (lib/sandbox_orchestration.py:522 area): wraps the whole worktree-creation-through-verification body in `worktree_lock.acquire(repo_path, branch, who, wait_s=0)`. Not held → return a `{"passing": False, "verdict": "worktree locked", ...}` result naming the holder, letting the pipeline's existing redispatch/backoff handle the retry (no new retry logic).
- `cleanup_sweep.sweep_worktrees` loop, just before `remove_worktree`/`backup` act on a `wt`: check `worktree_lock.holder(Path(wt["clone"]), wt["branch"])`; if not `None`, short-circuit to `"review"` with the reason naming the holder, instead of touching the worktree. `decide_worktree()` itself is untouched (still pure, still unit-tested as-is) — this is a pre-condition on *acting*, not a change to the decision logic.

### 2. Tools Health card — `lib/tool_coverage.py` (new)

```python
def declared_tools(root: Path | None = None) -> dict[str, list[str]]   # tool name -> ["file:line", ...], AST-only, no imports
def local(declared=None) -> dict                                       # {"machine": ..., "tools": {name: {"found": bool}}}
def _remote(host: str) -> str                                          # ssh, fixed command, --local --json
def everywhere(macs=None, remote=_remote, local_fn=local) -> list[dict]
def rows(per: list[dict]) -> list[dict]                                 # one Health-card dict per machine
```

`declared_tools()` AST-walks every `test_*.py` under the repo (same glob family `cleanup_sweep.worktree_roots()`/`affected_tests._TEST` already use, excluding `node_modules`/`.git`), resolving:
- `@pytest.mark.requires_tool("x", ...)` decorators directly,
- `pytestmark = pytest.mark.requires_tool(...)` module-level assignment (single or list),
- the indirection seen in real code (`needs_node = pytest.mark.requires_tool("node")` bound to a name, then used as `@needs_node` elsewhere) — resolve module-level `Name = pytest.mark.requires_tool(...)` bindings first, then match decorators against that map.

Scope: `requires_tool` tool names only — not `require_path`/`require_macos`. The ticket's own concrete example ("a missing ripgrep is seen before it skips tests") is a tool-name case; a declared *path* (e.g. `~/.claude/organize`) is machine-specific data, not a named capability, and doesn't fit "which declared tools it has/lacks" the same way. Flagging this scope call plainly rather than silently folding paths in.

Severity policy and registration as `("tools:coverage", "Declared tools per Mac", lambda: tool_coverage.rows(tool_coverage.everywhere(reach)), CROSS_MACHINE_BUDGET_S)` added to `default_checks()` (lib/health_checks.py) — zero dashboard changes, reusing `_reachable(reach, dev)` to skip an asleep Mac rather than waiting on it, same as `check_sync_stuck`/`check_repo_sync_everywhere`.

## Decisions

<!-- marvin:decisions -->
### lock-wait: When the ticket executor's own worktree lock is already held (a duplicate dispatch of the same ticket), what should the second attempt do?
- [x] Return "busy" at once (wait_s=0), naming the holder; the pipeline's existing redispatch/backoff retries later (Recommended, simplest, no new blocking in the dispatcher)
- [ ] Block for a bounded wait (e.g. 60s, matching code_sync's RUN_LOCK_WAIT_S) before giving up

### coverage-severity: Severity when this Mac is missing a declared tool
- [x] Yellow whenever any declared tool is missing here (visibility first; a skip is tolerated infra behavior, but still worth a flag) (Recommended)
- [ ] Green always — informational list only, since the existing INFRA skip already tolerates it and this card shouldn't nag
- [ ] Yellow only when a tool is missing on *every* registered Mac (a truly absent capability, not just this machine's gap)

## Tests (written first)

From "How we'll try to break it" + the Attacks-equivalent misuse list:

1. **Two helpers, same worktree, same second (real processes)** — spawn two real subprocesses (`subprocess.Popen`, not two fds in one process) both calling `worktree_lock.acquire` on the same `(repo_path, branch)`; assert exactly one gets `held=True` and the other gets `held=False` with a `holder` naming the first's pid/ticket.
2. **Stale lock (dead process) is taken over, never waited on forever** — acquire in a subprocess, kill it (`SIGKILL`) without letting it release, then assert a fresh `acquire(wait_s=0)` succeeds immediately (no sleep/timeout needed) and `holder()` returns `None` beforehand.
3. **Empty lock file** — `touch` a zero-byte lock file, assert `holder()` returns `None` (free) rather than raising, and `acquire()` succeeds.
4. **Corrupt lock file content** (garbage bytes, truncated JSON) — same: never raises; `acquire()` still works; `holder()` while actually held returns `{"unparseable": True, ...}` rather than crashing the sweep.
5. **cleanup_sweep skips a locked worktree** — a worktree whose lock is held (real subprocess) is reported in `review` with a reason naming the holder, and `remove_worktree`/`backup` are never called for it (mock to assert zero calls).
6. **cleanup_sweep acts normally on an unlocked worktree** — regression: existing remove/backup behavior unchanged when no lock exists.
7. **Lock file never shows up as "uncommitted edits"** — after `acquire()` writes content, `git status --porcelain` in the worktree is empty (proves the file truly lives outside the working tree, not just gitignored).
8. **Lock acquired before the worktree exists** — `acquire(repo_path, branch, ...)` works (and blocks a second racing `_create_worktree` call for the same branch) when `worktree_path` has not been created yet.
9. **Wrong permissions** — lock directory not writable (e.g. read-only `.git`): `acquire()` raises a clear, caught error rather than hanging or corrupting state; caller (execute_ticket / sweep) treats it as "couldn't lock, skip" not a crash.
10. **Concurrent cleanup_sweep runs** — two sweep invocations at once (the sweep's own existing single-flight lock already prevents this; add a test asserting worktree-lock checks still behave correctly if that single-flight guard is ever bypassed, e.g. a direct call to `sweep_worktrees()`).
11. **A tool declared under two names / two files** — `declared_tools()` merges locations for the same tool name declared in more than one test file into one entry's location list, not duplicate/conflicting entries.
12. **A Mac that hasn't reported yet (unreachable)** — `everywhere()` returns `{"machine": ..., "known": False, "error": ...}` for an SSH timeout/refusal, never a crash and never a false "0 missing".
13. **Empty/huge/malformed declared-tools input** — a test file with zero `requires_tool` usages (empty declared set → card shows "no tools declared" cleanly, not an error); a huge repo scan (hundreds of test files) completes within the check's budget; a malformed decorator call (e.g. `@pytest.mark.requires_tool()` with no args, or a non-literal/dynamic argument) is skipped gracefully, not a crash, and doesn't silently drop other valid declarations in the same file.
14. **Indirection resolution** — `needs_node = pytest.mark.requires_tool("node")` bound to a name and applied via `@needs_node` elsewhere in the file resolves to the same tool as a direct `@pytest.mark.requires_tool("node")` decorator (mirrors the real `test_resume_check.py` pattern).
15. **Each dependency failing**: `shutil.which` unavailable/erroring for a tool name → that tool reported as "found: unknown" not crashing the whole row; SSH to a remote Mac refusing/timing out → that Mac's row is "unknown", others unaffected.
16. **A person's mistake** — a developer adds `@pytest.mark.requires_tool("rg")` to a test but misspells the marker name (`require_tool`, no `s`) — verify the scan doesn't silently match the misspelling as a real declaration (i.e. it only matches the exact registered marker name), so a typo doesn't get reported as "declared" when pytest itself would warn/ignore it as unknown.

## Task List

1. `lib/worktree_lock.py`: `acquire()` + `holder()`, built on the flock-on-fd pattern from `code_sync._run_lock`, keyed by `(repo_path, branch)` under `.git/marvin-worktree-locks/`.
2. `lib/tests/test_worktree_lock.py`: tests 1–4, 7–9 above (real-subprocess test included).
3. Wire `sandbox_orchestration.execute_ticket` to acquire the lock around the whole per-ticket body; on `held=False`, return a non-passing result naming the holder (per the `lock-wait` Decision).
4. `lib/tests/test_sandbox_orchestration.py`: test 8, plus a collision test for two `execute_ticket` calls on the same ticket.
5. Wire `cleanup_sweep.sweep_worktrees` to check `worktree_lock.holder()` before `remove_worktree`/`backup`, downgrading to `"review"` with the holder named when locked.
6. `lib/tests/test_cleanup_sweep.py`: tests 5, 6, 10.
7. `lib/tool_coverage.py`: `declared_tools()` (AST scan + indirection resolution), `local()`, `_remote()`, `everywhere()`, `rows()`.
8. `lib/tests/test_tool_coverage.py`: tests 11–16.
9. Register the `tools:coverage` tuple in `health_checks.default_checks()`; apply the severity policy from the `coverage-severity` Decision.
10. `lib/tests/test_health_checks.py`: card appears in `default_checks()`'s list, `run_all()` output shape, asleep-Mac skip via `reach`.
11. Update `docs/adr/` (new short ADR or an addition to the existing #826 pipeline ADR) recording the lock-key choice (`.git`-based, not worktree-internal) and the tool-coverage scope decision (names only, not paths), per CONTEXT.md's domain-doc convention.