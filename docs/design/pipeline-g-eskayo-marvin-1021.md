## North-star fit

**Reuses:** `ciState()` and `checkRow()` in `dashboard/webhook-server/ci_status.js` (marvin#1099/#555) — the single pure-classification layer every consumer already goes through: `assertChecksGreen` (merge gate), `ownBlocker`/`markBlocked` and `listPipelinePrs`'s `pr.checks` (`dashboard/electron/main/mr_review.js:258,404`), which feeds `CheckProgress.jsx` and `prState.js`. A fix at this one layer propagates everywhere without touching any of those call sites — confirmed by reading them: `mr_review.js:404` calls `ciState`/`checkRuns` **without** the gate's `ignore` list, which is exactly why a cancelled macOS job currently reads as `'failed'`/blocks Approve in MR Review even after #1117 made the merge gate itself ignore it.

**Simplest sufficient approach:** classify a `CheckRun` as never-started using a field already present on the rollup — `startedAt` is null/absent only when GitHub never put it `IN_PROGRESS` (its documented semantics match the ticket's own wording, "cancelled... with no steps run"). No new network call, no GitHub Jobs-API lookup, no rerun, no Electron wiring, no new field threaded through `ciState`'s return shape. A prior attempt at this ticket (see `origin/backup/pipeline/g-eskayo/marvin#1021-20261207`, which failed verification after 3 iterations per the issue's 2026-12-07 comment) built a `jobIdFromDetailsUrl`/`fetchJobSteps`/`markNeverStarted` auto-rerun pipeline across 9 files with an `exec`-injected REST call and an `attempted`-Set — real complexity for a requirement that is purely a classification/display fix. This plan deliberately drops the auto-rerun machinery: it was one of three alternative "pick a fix" options in the ticket, and the fix actually shipped (#1117: move `python-tests` to `ubuntu-latest`) already satisfies acceptance criterion 2 for marvin's own CI (confirmed: `.github/workflows/ci.yml` has no `macos` runner left; #1117 is **closed** and its body already records the cause — "GitHub warns of capacity constraints on macOS arm64... 20 cancelled" over 31 runs, root-caused to `#935`'s PR waiting 17 min). What's left, and all that's left, is criterion 1: MR Review's display/classification of a cancelled-with-no-runner check, which still matters for any other project repo whose required check genuinely needs a macOS/iOS runner.

**Resources:** two one-line branches in two existing pure functions, plus one small addition to a presentational component — strictly fewer tokens, less surface, and less to keep correct than the no-runner Jobs-API path (which also unconditionally needs `actions:write` and makes an extra `gh api` round trip on every cancelled check).

**Capability:** removes a dashboard false reading ("your code is broken") for a GitHub-capacity hiccup that isn't the user's doing, and un-blocks Approve where `ownBlocker` would otherwise wrongly hold it — strictly more capable, nothing is done *for* Gil that reduces his agency.

**Which machine:** this is a dashboard/webhook-server source change with no GitHub-write side effects — runs through the normal pipeline worktree/CI, no machine-specific concerns.

## Decisions

None. The two things that look like open design forks both resolve from the ticket's own text and the existing code:
- *Which fix to implement* — the ticket's "pick a fix" bullet lists alternatives joined by "or"; one (ubuntu-latest) is already shipped and closed (#1117), so this PR implements only the still-open acceptance criterion (the display fix), not the other two alternatives (capping concurrency, auto-rerun) — neither is needed now that the root cause for marvin's own CI is gone, and a Decision isn't needed just to confirm "don't redo already-shipped work."
- *How to detect "no steps ran"* — `startedAt` absent on a `CANCELLED` `CheckRun` is GitHub's own signal for this, not an arbitrary choice between equally-valid options.

## Tests first

All in `dashboard/test/`, vitest, written/red before touching `ci_status.js` or `CheckProgress.jsx`.

**`ci_status.test.js`** (must first *split* the existing generic-failure-list test at lines 16–19, which currently asserts `CANCELLED` with no `startedAt` is `'failing'` — that assertion is the behavior this ticket changes, so it moves out of the shared loop into its own cases):
1. `CANCELLED` with no `startedAt` at all → `ciState` buckets it into `pending`, not `failing`; overall `state` is `'pending'`. *(ticket's core requirement)*
2. `CANCELLED` **with** a `startedAt` (a real cancel, mid-run) → unchanged, still `'failing'`. *(ticket's explicit break-it case: "a job cancelled after it started... must still read as cancelled")*
3. **Five PRs pushed at once:** five independent rollups, each with its own never-started `CANCELLED` check (distinct names) and a mix of other states, run through `ciState` — each is classified correctly on its own; none leaks into another (the function is pure/stateless, no shared mutable tracking is introduced). *(ticket's other explicit break-it case)*
4. A `CANCELLED` check with a garbage/malformed `startedAt` (e.g. `"not-a-date"`, whitespace, a non-empty junk string) is still treated as "it started" (fail-safe: only a genuinely falsy `startedAt` gets the softer reading; ambiguous data never gets silently reclassified away from `failing`).
5. The gate's own `ignore` list (`gateCheckNames()`) still short-circuits a never-started check exactly as it does today — never counted at all, regression check on the existing `describe('ciState with checks the gate covers', ...)` block.
6. `StatusContext` (commit-status) entries are unaffected — there's no `CANCELLED` state value in that API shape, confirm the branch is untouched.
7. Repeats/idempotence: calling `ciState` twice on the identical rollup (including a never-started entry) returns an identical result both times.
8. `assertChecksGreen` with a never-started check: still resolves into the existing `CI_PENDING` refusal path (wait, don't send back), never `CI_FAILED`.

**`check_runs.test.js`** (must first *split* the "every finished conclusion counts as done, failed or not" test at lines 30–35, which currently bakes `CANCELLED` into the generic failed-set with no `startedAt` — pull it out):
9. `checkRow()`/`checkRuns()` for `CANCELLED` + no `startedAt` → `{ status: 'not-started', done: false }`.
10. `checkRow()`/`checkRuns()` for `CANCELLED` + a real `startedAt` → unchanged `{ status: 'failed', done: true }`.
11. Stale state via the existing `newer()` dedup: a never-started entry beside an **older, already-finished** entry for the same check (e.g. a previous push's pass/fail) — the never-started one wins (it's the current attempt).
12. Stale state, the other direction: a never-started entry beside a **fresh `IN_PROGRESS`** entry for the same check (someone reran it on GitHub and it's now actually running) — confirm the existing dedup still resolves to one row and picks correctly (no regression from the new status value).
13. A person's mistake: two sequential polls of the same check — first poll `CANCELLED`/no `startedAt` (`not-started`), second poll (after a manual GitHub rerun) `IN_PROGRESS` with a real `startedAt` — reclassifies normally, no leftover `not-started` state.
14. A never-started check missing even a `name` → still gets a row (`'check'` fallback), status `not-started`.
15. `checkRuns()` does not change what `ciState` decides, extended to include a never-started entry (mirrors the existing cross-check test at line 76).

**`check_progress_view.test.jsx`**:
16. A row with `status: 'not-started'` renders its own icon/tone distinct from `✗`/red (not read as a failure at a glance), and the name cell's `title` attribute contains "GitHub didn't start this check (no runner)".
17. A never-started check does **not** appear in the collapsed view's "Still running: …" line (it isn't running) — bar/count math (`N of M done`) still excludes it from `done` the same way a `queued` row does today.
18. The existing "a failed check is marked ✗" test (line 38) is unaffected — a real, started-then-cancelled check still renders `✗`.

## Task List

1. `dashboard/test/ci_status.test.js`: split out the `CANCELLED` case from the shared failure-list test; add tests 1–8 above.
2. `dashboard/test/check_runs.test.js`: split out the `CANCELLED` case from the shared "every finished conclusion" test; add tests 9–15 above.
3. `dashboard/test/check_progress_view.test.jsx`: add tests 16–18 above.
4. `dashboard/webhook-server/ci_status.js` — `ciState()`: in the `CheckRun` branch, add `else if (c.conclusion === 'CANCELLED' && !c.startedAt) pending.push(name)` before the `FAILED.has(c.conclusion)` check.
5. `ci_status.js` — `checkRow()`: when `done && concl === 'CANCELLED' && !c.startedAt`, return `{ status: 'not-started', done: false, ... }` instead of falling into the `FAILED.has` → `'failed'` path; every other branch (StatusContext, other conclusions, started-then-cancelled) stays untouched.
6. `dashboard/src/components/CheckProgress.jsx`: add `'not-started'` to `ICON`/`ICON_TONE` (a neutral glyph/tone, not red); when rendering a row with `status === 'not-started'`, set the name cell's `title` to `` `${r.name} — GitHub didn't start this check (no runner)` `` instead of just `r.name`.
7. `CONTEXT.md` (~line 1684, the merge-gate paragraph): add one clause noting a check cancelled before any runner picked it up waits (`CI_PENDING`), citing #1021, instead of failing.
8. Run the full dashboard test suite and `lib/tests/test_required_checks.py`-style CI-shape checks to confirm nothing else reads `CANCELLED` as an unconditional failure.
9. Open the PR: "Closes #1021"; cite #1117 by name as the already-landed cause-and-fix half of acceptance criterion 2 for marvin's own CI, and describe this PR as the remaining general classification/display fix (criterion 1) for any repo's checks.