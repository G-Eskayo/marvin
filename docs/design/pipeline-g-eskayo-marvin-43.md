## North-star fit

**Reuses before adding anything new:**
- `lib/task_dispatch.dispatch(..., need="bench", ...)` — the `bench` work tag and its Mac-fallback rule already exist (`task_dispatch.py:91` `FALLBACK_NEEDS = frozenset({"test", "bench"})`, CONTEXT.md's "Work tags" / ADR 0069 amendment). No dispatch plumbing to invent.
- `lib/box_runner.py`'s `submit()`/`run()` async split and `make_bundle()`/`box_head()` — the exact pattern for "get an unmerged commit onto the pull-only box, run something, never block the caller." Bench dispatch mirrors this rather than re-deriving a bundle-transfer mechanism.
- `lib/vm_run.py:run(image="marvin-test", repo_dir=..., command=...)` — CONTEXT.md's "Third node" section already assigns bench A/B numbers to role (b2), the disposable `marvin-test` VM. Reused as the execution sandbox rather than running bench on a live Mac.
- `lib/mr_raiser.py:raise_mr`'s injectable `fit_check` callback (`_post_fit_check`/`_default_fit_check`, called right after `open_pr`) — the standing pattern for "best-effort, non-blocking PR check." Bench triggering adds a sibling `bench_check` callback at the same call site, not a new pipeline stage.
- `bench/cost_report.py` — already aggregates saved `bench.py` result JSON into base-vs-treat tables with bootstrap intervals. Reused for the comparison/report, not reimplemented.
- `fnmatch`-style glob matching against changed paths, same semantics `run-check.sh`'s `"paths"` field already documents ("bash globs, where `*` crosses `/`") — reused as the trigger condition instead of a new DSL.
- `gh pr comment` via the `bin/gh` gate (same call shape as `fit_check.post` / `ticket_pipeline.py`'s `gh("pr", "comment", ...)`) for posting results — no new reporting channel.

**Why this is the simplest sufficient approach:** every moving part (dispatch, bundle transfer, sandboxed execution, async non-blocking PR comment, A/B aggregation) already exists for an adjacent purpose; this ticket is composition, not new infrastructure. The one genuinely new piece — turning the worktree's `skills/`+`claude-config/` into something bench can treat as a profile inside the VM — is kept to a small overlay script, not a redesign of `bench.py`'s profile model.

**Where it spends tokens:** real cost, by design — each trigger is a handful of live `claude -p` sessions (bench's own preflight in `bench.py:main()` already estimates and can abort on quota). This is why the task subset and repeat count are a Decision below rather than a guess, and why the owner's "no nightly sweep" rule is enforced by making this PR-event-triggered only, never polling.

**Phone-OS fit:** none directly — this is build-quality infrastructure, not a user-facing surface.

**More capable or more passive:** more capable. Today a regression in a skill/prompt/routing change ships silently unless someone remembers to run bench by hand; this makes that check automatic and visible on the PR, same spirit as the existing fit-check and auto-merge gates.

## Tests to write first

Issue #43 has no "How we'll try to break it"/Attacks list (it's a Decision-template issue, not a build-spec one), so these are derived from the misuse categories north-star testing requires, anchored to the real collaborators (`task_dispatch`, `vm_run`, `bench.py`, `gh`) rather than mocks that would hide their rules:

1. **No trigger when nothing relevant changed** — a diff touching only, say, `lib/health_checks.py` never calls `task_dispatch.dispatch`.
2. **Triggers on exactly one relevant file** — a diff touching one `skills/*/SKILL.md` does call it.
3. **Glob precision, not substring** — a file like `lib/skills_catalog.py` (outside `skills/`) must NOT trigger just because the string "skills" appears in its path.
4. **Deletions count** — a diff that deletes a `claude-config/CLAUDE.md` line still counts as touching that path (uses `git diff --name-only`, not just added lines).
5. **Dispatch unreachable** — `task_dispatch.dispatch` raises/returns `unreachable`/`timed_out` for `need="bench"`: the submit path must never raise into `raise_mr`, and must still produce a reported outcome, not silence (Watts check).
6. **Bundle has no shared history** — mirrors `box_runner.make_bundle`'s existing `RuntimeError` for a box whose checkout shares no merge-base with the PR's head; caught and reported as "couldn't prepare the run," not a crash.
7. **Run times out / VM never boots** — classified distinctly from a real regression (reuses `box_runner.classify`'s timeout/offline/error split and `bench.py`'s own `INFRA_ERROR_MARKERS`/quota exclusion), never reported as "FAIL."
8. **Account/plan quota already at its limit** — the triggered run must go through `bench.py`'s existing preflight quota check / `--stop-above`, not bypass it, and must report "stopped early (quota)" rather than partial numbers presented as complete.
9. **`gh pr comment` fails** (PR already closed/merged by the time the async job finishes, rate-limited, network down) — best-effort, logged, never crashes the background worker, never retries forever.
10. **Two PRs trigger concurrently** — both get benched independently; dispatch's own concurrency bookkeeping (`dispatch_concurrency.py`) isn't bypassed or duplicated by a second, ad hoc lock.
11. **Idempotent per (PR, head SHA)** — a second scan pass over the same unchanged head must not spawn a duplicate run or post a duplicate comment (same dedup shape as `ticket_pipeline._flagged_before`/`_mark_flagged`).
12. **Stale run after a force-push** — a run started against an old head that finishes after a new commit landed must label its comment with the SHA it actually measured, never imply it reflects the PR's current state.
13. **Box never pushes or touches GitHub** — the dispatched command run on mac-mini-2012 must not call `gh`/push anything (ADR 0069, pull-only); only the Mac-side async worker posts the PR comment, after reading the box's result.
14. **Malformed/truncated result JSON** — a result file bench.py (or something between runs) left huge/non-UTF8/partial must not crash the comparison step; treated as "no result for this task."

## Decisions

<!-- marvin:decisions -->
### candidate-source: How does the triggered bench run see the PR's actual candidate code?
- [ ] A: Ship the PR's head commit to mac-mini-2012 as a git bundle (reusing `box_runner.make_bundle`/`box_head`, the same trick the merge gate already uses since the box is pull-only), then run it inside the existing `marvin-test` disposable VM (`vm_run.py`) with a small ephemeral profile that overlays just the worktree's `claude-config/`+`skills/` onto a copy of the VM's baseline `~/.claude` (credentials, hooks, memory stay baseline)
- [ ] B: Same overlay profile, but run directly on whichever Mac is free (no VM isolation) — cheaper and faster, more risk of a bench run leaving state behind on a machine Gil is working on
- [ ] C: Skip true candidate-vs-baseline comparison for v1; just re-run the existing fixed clean/marvin/lean `--repeat` comparison against whatever is already live, as a lighter smoke check, and treat exact-candidate comparison as a follow-up ticket

### task-subset: Which bench tasks and how many repeats per trigger? (cost/time bound — each repeat is a real `claude -p` session)
- [ ] A: A small fixed curated subset (3-4 tasks spanning fs + qa types) at `--repeat 3`
- [ ] B: The full 19-task suite at `--repeat 3` — most coverage, highest cost per PR
- [ ] C: Map changed paths to the task(s) they plausibly affect (e.g. a memory-layer change only runs recall tasks) — cheapest and most targeted, needs a new path→task relevance map that doesn't exist yet

### regression-baseline: What is "outside 2σ of the --repeat baseline" measured against?
- [ ] A: A stored baseline file (mean, σ, n per task+metric), refreshed whenever a bench-relevant push lands on `main`; the PR's run is checked against that stored file (needs persisted state + a second, still trigger-based, refresh point on `main` pushes)
- [ ] B: No persisted state — each trigger's own `--repeat N` on the PR branch only flags internal instability, not a true before/after regression (weaker signal, zero staleness risk)
- [ ] C: Run the task subset twice per trigger — once checked out at the PR's base, once at its head, in the same job — directly comparing the two every time, never goes stale, roughly double the cost of whatever task-subset is chosen above

### regression-metric: Which measured value(s) count toward the 2σ regression bar? (pick any)
- [ ] Correctness score only (quality floor)
- [ ] cost_usd / total_tokens (north star 1: token cost)
- [ ] wall_s (latency)
<!-- marvin:decisions -->

## Task List

1. Write `lib/tests/test_bench_trigger.py` first, covering misuse cases 1–14 above against a new `lib/bench_trigger.py` (fake-but-faithful `dispatch`/`gh` hooks, same injection style as `mr_raiser`'s tests).
2. `lib/bench_trigger.py`: `touches_bench_paths(worktree, base) -> bool` — `git diff --name-only base...HEAD`, matched with `fnmatch` against a `BENCH_RELEVANT_PATHS` glob list (`skills/*`, `claude-config/*`, `bench/*`), mirroring `run-check.sh`'s documented glob semantics.
3. `lib/bench_trigger.py`: `submit(ticket_ref, worktree_path, pr_url)` — quick, best-effort (never raises), checks `touches_bench_paths`, and if true spawns a detached subprocess (same shape as `box_runner.submit`) that does the real work; returns at once.
4. `lib/bench_trigger.py`: `run(...)` worker — builds the bundle (`box_runner.make_bundle`/`box_head`), dispatches a single shell command via `task_dispatch.dispatch(need="bench", fallback=True, ...)` that: checks out the bundle on the box, runs `vm_run.py --image marvin-test --repo-dir <checkout> -- <bench invocation>` inside it, per the **candidate-source** decision.
5. Small overlay script (`bench/profiles/pr_profile.sh` or inline in the dispatched command) that builds an ephemeral bench profile from `~/work`'s `claude-config/`+`skills/` over the VM's baseline `~/.claude`, per the **candidate-source** decision.
6. Wire the chosen **task-subset** and **regression-baseline** mechanics into the dispatched `bench.py` invocation and a small comparison step (reusing `bench/cost_report.py`'s aggregation rather than rewriting it), gated on the **regression-metric** decision.
7. `lib/bench_trigger.py`: `post_result(...)` — formats the comparison as a markdown table and posts it via `gh pr comment` (same call shape as `fit_check.post`), labeled with the measured SHA, classifying timeout/offline/quota distinctly from an actual regression (reusing `box_runner.classify`'s split).
8. Dedup per (PR, head SHA) before dispatching or posting, mirroring `ticket_pipeline._flagged_before`/`_mark_flagged`.
9. Wire `bench_trigger.submit` into `lib/mr_raiser.py:raise_mr` as a new injectable `bench_check` callback, called alongside `fit_check` right after `comment_on_ticket`; add the matching `lib/tests/test_mr_raiser.py` cases (called-with-right-args, never-blocks-on-failure) per the existing `fit_check` test pair.
10. If `regression-baseline` resolves to option A: add the baseline-refresh step (same trigger-based `touches_bench_paths` check, fired on pushes to `main`, writing the stored baseline file) and its own tests.
11. Write `docs/adr/0086-automatic-bench-triggering.md` (Status/Context/Decision, cross-linking ADR 0069's bench-tag fallback amendment) capturing the owner's answer plus the resolved Decisions above.
12. Run the full Python suite locally before raising the PR (per `feedback-full-suites-before-hand-merge`), and confirm `fit_check`'s own budget checks (`MAX_NEW_SOURCE_FILES`, `MAX_NET_LINES`) aren't blown — if they are, say so in the PR rather than silently exceeding them.