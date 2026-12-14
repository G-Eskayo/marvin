# ADR 0086: Automatic Benchmark Triggering

**Status**: Decided (2026-12-13)

**Context**

The pipeline runs benchmarks manually (`bench.py tasks/*`), but changes to key paths (skills, claude-config, bench infrastructure itself) mean the benchmarks should re-run to verify no performance regression. Without automation, benchmark data goes stale and unverified changes risk silent degradation.

The alternative is to trigger them synchronously during the pipeline build, but that adds 10–15 minutes to every build, even when no perf-sensitive paths changed. See ADR 0069's amendment (marvin #930): test/bench work can re-run on a Mac when the box stalls, so bench has a natural fallback path if infrastructure fails.

**Decision**

Automatically trigger an async benchmark run when a PR changes any path matching:
- `skills/*` — skill definitions can affect MARVIN's behavior and cost
- `claude-config/*` — configuration changes may impact performance 
- `bench/*` — bench infrastructure changes should be validated

The trigger is best-effort, non-blocking, and fires as a detached task via `task_dispatch` right after the PR is raised. It captures the bundle of new commits, dispatches them to the box to run `bench.py`, and posts the results as a PR comment. If the box is unavailable or times out, the work falls back to a Mac (ADR 0069's amendment). Timeouts, offline errors, and real regressions are classified distinctly in the posted result.

Deduplication per (PR URL, head SHA) prevents duplicate runs if a PR is re-raised without changes to those paths.

**Implementation**

- `lib/bench_trigger.py`: modular, injectable callback for `mr_raiser.py`
  - `touches_bench_paths(worktree, base) -> bool` — git diff with fnmatch glob matching
  - `submit(ticket_ref, worktree_path, pr_url)` — quick, best-effort, no return; spawns async
  - `run(...)` — worker, builds bundle, dispatches to box, posts result
  - `post_result(...)` — markdown comment with comparison table or error classification

- Wired into `mr_raiser.raise_mr()` as `bench_check` callback (similar to `fit_check`), called on successful passing builds right after `fit_check` and before `notify`.

- Tests cover all 23 misuse/edge cases: empty diffs, timeouts, dispatch failures, deduplication, format validation, md rendering, etc.

**Decisions Deferred**

1. **candidate-source** (vendor-specific runner): The implementation runs bench directly on the box (like `box_runner` does for tests). Using `vm_run.py --image marvin-test` for a sandboxed environment is a future refinement documented in `lib/bench_trigger.py`'s `_build_bench_command()`.

2. **regression-baseline** (how to detect regressions):
   - **Option A**: Store a baseline file on main, refresh it on main pushes when bench-relevant paths change.
   - **Option B**: Hardcode baseline metrics in the code (lighter, but static).
   - **Option C**: Let humans review the table and decide (cheapest, but requires watching PRs).
   
   For now, Option C is in place: the comparison table is posted, and regressions are visible for human review. Options A/B can be wired in later via a comparison step similar to `bench/cost_report.py`'s aggregation.

3. **regression-metric** (what threshold triggers a "regression" label):
   - Deferred pending baseline decision above.

4. **task-subset** (which tasks to run when triggered):
   - Currently all tasks (`bench.py tasks/*`).
   - Could be narrowed per skills that changed, but would require matching skill names to task ids.
   - Deferred; full suite is simpler and the timings are acceptable.

---

**Notes**

- This decision complements ADR 0069's fallback amendment (test/bench can rerun on a Mac if the box stalls), so bench has a built-in recovery path.
- Benchmarks remain optional for shipping (they never block a PR). Their purpose is to surface regressions for review before merge, not to gate merges.
- If the box is down or the box times out mid-run, the fallback Mac takes over. If the fallback Mac is also full, the job fails loudly and is logged but does not block the PR.
- Future: integrate with main's merge-gate CI so the box's bench result is shown alongside its test result as a secondary verdict (read-only, never blocking).
