## North-star fit

**Reuses:** the existing pure-parsing pattern in `dashboard/webhook-server/ci_status.js` — `ciState` (line 12) and `checkRow` (line 37) already classify a raw GitHub check-run object into a verdict; this fix only widens their "is this check finished" test, it doesn't add a new code path. `fetchMainCiStatus` (`merge_facts.js:39`) already maps REST fields into the same `{name, status, conclusion}` shape `ciState` expects — the fix extends that one mapping line to carry `completed_at`→`completedAt` through, reusing the identical camelCase convention `checkRow` already uses for the PR rollup (`c.completedAt`, line 47). No new file, no new abstraction.

**Simplest sufficient approach:** one predicate — "finished = `status === COMPLETED` OR (`conclusion` is set AND `completedAt` is set)" — replaces the current `status !== COMPLETED` check in both `ciState`'s `CheckRun` branch and `checkRow`. No new field, no new types, no schema change to the gate's refusal payloads.

**Resources:** zero added cost — same synchronous parse of data already fetched; no extra GitHub calls, no extra storage. It *saves* the 90 minutes of blocked merging the ticket describes, which is the whole point.

**User capability:** leaves the owner more free, not more passive — the queue keeps draining on a stale-but-finished GitHub status without a person noticing and manually bypassing the gate, which is exactly the north star named in the ticket ("the merge queue drains without a person; a stale GitHub status never stops it").

**Ticket's stated fit:** ticket has no explicit north-star-fit section of its own beyond the "North star" line quoted above; checked against the code and it holds — `mainStateFrom`/`enrichForOrder` both route through `ciState` alone, so fixing `ciState` (plus the REST mapping that feeds it for main's head) covers both the PR rollup and main's head check as the acceptance criteria require, with no second code path to patch.

## Tests to write first

All in `dashboard/test/ci_status.test.js` unless noted. Existing `run(name, status, conclusion)` helper gets a 4th optional arg `completedAt = null`; existing 3-arg call sites are unaffected.

1. **(Acceptance)** `run('x', 'IN_PROGRESS', 'SUCCESS', '2026-12-09T18:53:51Z')` → `ciState([...]).state === 'passing'` (fails on today's code — this is the ticket's reported bug).
2. **(Acceptance)** same shape with `conclusion: 'FAILURE'` → `state === 'failing'`, `failing` names it.
3. **(Acceptance)** `IN_PROGRESS` with `conclusion: null` (no `completedAt` either) → stays `pending` (already passes today — guards against a regression that makes everything "finished").
4. **(Misuse: malformed/partial data)** `conclusion` set but `completedAt` missing/null, `status: IN_PROGRESS` → stays `pending`. A verdict alone isn't enough; GitHub must also say when.
5. **(Misuse: malformed/partial data)** `completedAt` set (truthy) but `conclusion` missing/null, `status: IN_PROGRESS` → stays `pending`. A finish time alone isn't a verdict.
6. **(Misuse: empty string)** `completedAt: ''` (GitHub sometimes emits empty string rather than omitting the field) with `conclusion: 'SUCCESS'`, `status: IN_PROGRESS` → stays `pending` (empty string must not be treated as "set").
7. **(Misuse: unexpected value)** finished-by-conclusion+completedAt with an unrecognized `conclusion` string (not in `FAILED`, not `SUCCESS`) → `passing`, matching the existing "skipped/neutral count as fine" rule once a check is finished.
8. **`checkRow` consistency** (new case in `dashboard/test/check_runs.test.js`, exercised via `checkRuns`): the same stale-but-finished run (`status: IN_PROGRESS`, `conclusion: SUCCESS`, `completedAt` set) → `done: true`, `status: 'passed'`. This stops the UI row (checkRow) and the gate's verdict (ciState) from disagreeing on the exact same input — the mismatch the owner actually saw.
9. **`checkRow` consistency, failing case** — same shape with `conclusion: 'FAILURE'` → `done: true`, `status: 'failed'`.
10. **(Dependency: REST API shape)** in `dashboard/test/merge_queue_main_state.test.js`: `fetchMainCiStatus` fed a check-run line with `status: "in_progress"`, `conclusion: "success"`, `completed_at: "2026-12-09T18:53:51Z"` → `state === 'passing'` (fails today: the `--jq` query doesn't select `completed_at`, so it never reaches `ciState`). Extend that file's local `run(name, status, conclusion)` helper with an optional 4th `completed_at` arg.
11. **(Dependency: REST API shape, missing field)** same but `completed_at` absent/null, `status: "in_progress"` → stays `pending` — a GitHub payload that hasn't backfilled `completed_at` yet must not be guessed as finished.
12. **(Scale, mirrors the existing 120-run test)** one stale-but-finished run among 120 otherwise-normal completed runs → still correctly resolves to `passing`/`failing` per the stale one's conclusion, at the same performance shape as the existing large-rollup test.

Categories from the ticket's instructions not applicable here, stated rather than forced: concurrency/repeats, wrong permissions, and stale application state don't apply — `ciState`/`checkRow`/the REST mapping are pure, synchronous, idempotent data transforms with no shared state; existing tests for `gh` failures/malformed JSON (merge_queue_main_state.test.js lines 109-112) already cover "dependency fails," unchanged by this fix. No real ambiguity surfaced — the ticket is mechanical and concrete, so no Decisions section is needed.

## Task List

1. In `dashboard/webhook-server/ci_status.js`, extend the `run` test helper in `ci_status.test.js` and add tests 1–7 above (red).
2. Fix `ciState`'s `CheckRun` branch (line 22-26): compute `finished = c.status === 'COMPLETED' || (!!c.conclusion && !!c.completedAt)`; use `finished` in place of the current `c.status !== 'COMPLETED'` check. Verify tests 1–7 go green; re-run the full `ci_status.test.js` suite for no regressions.
3. Add tests 8–9 to `dashboard/test/check_runs.test.js` (red), then fix `checkRow` (line 43-47) with the same `finished` predicate, feeding it into the existing `done`/`status` computation. Verify green, no regressions in `check_runs.test.js`, `check_progress.test.js`, `mr_review.test.js`, `dashboard_gh_api.test.js`.
4. Add tests 10–11 to `dashboard/test/merge_queue_main_state.test.js` (red), extending its local `run` helper with an optional `completed_at` arg.
5. Fix `fetchMainCiStatus` in `merge_facts.js` (line 41): change the `--jq` selector to `'.check_runs[] | {name, status, conclusion, completed_at}'` and add `completedAt: r.completed_at || null` to the mapped rollup object (line 46). Verify tests 10–11 green.
6. Add test 12 to `merge_queue_main_state.test.js` (extends the existing 120-run pattern), confirm green.
7. Run the full dashboard vitest suite (`npm test` under `dashboard/`) to confirm no regressions anywhere else that reads `ciState`/`checkRow`/`fetchMainCiStatus` (`merge_order.js`, `merge_facts.js`, `gh_watch.js` call sites).