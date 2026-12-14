I now have everything needed to write the plan.

## North-star fit

**Reuses:** the existing per-code hold mechanism in `dashboard/webhook-server/merge_order.js` (`HOLD_UNTIL`, `HOLD_TEXT`, `stillHeld()`) and `merge_queue.js`'s `outcomeFor()`/`drain()` hold branch — the exact machinery already built for `OWNER_DECISIONS_UNBUILT`, `GATE_INFRA` and `MAIN_RED` (marvin#1097, #1261). It also reuses the already-working resume path: `memoryGuardCheck()` queues a curl `POST /approve {by:"memory-queue"}` (`merge.js:1174`), which lands on `mergeQueue.approve()` → `store.add()`, the same call path a human's Approve uses. No new mechanism, no new endpoint, no new polling — one new `until: 'memory'` branch in code that already exists for this exact purpose. `mergeOrder()` is also the one function both the webhook-server and the Electron dashboard's MR Review call (`mr_review.js:9`), so fixing it once fixes both `/merge-queue` and the dashboard's own rendering — no UI code changes needed.

**Simplest sufficient approach:** the bug is that `MEMORY_PRESSURE` was deliberately left out of `HOLD_UNTIL` (comment: "has its own resume"), which was true for the *resume* but wrong for *visibility* — leaving it out makes `merge_queue.js`'s `outcomeFor()` fall through to `kind: 'failed'` → `store.fail()`, which deletes the item from `items` (the thing `/merge-queue` and the dashboard actually read). Adding one map entry plus one unconditional-true branch in `stillHeld()` (so the hold never expires on its own, since nothing but a fresh approve should clear it) is the minimal fix. The `retryable` mismatch is a second, unrelated one-line bug: `refusal()` hardcodes `retryable: false` regardless of the `action` argument it's given.

**Resource cost:** negligible — a few lines of pure logic, no new I/O, no new process, no new timer/poll (explicitly required by the ticket).

**Phone-OS direction:** neutral-to-positive — one more place where "approved" durably means approved, which is a precondition for a phone client trusting the dashboard's queue state.

**More capable, not more passive:** yes — restores the owner's trust that "Approve" is a one-time action; today he has to notice and re-click, which is strictly more manual work than the system promised.

## Tests to write first

Two existing assertions currently *codify* the bug and must change, not just gain company:
- `dashboard/test/merge_queue.test.js:292` — `outcomeFor(refuse('MEMORY_PRESSURE'))` currently expects `kind:'failed'`; must become `{kind:'hold', until:'memory'}`.
- `dashboard/test/merge_queue.test.js:329` — same code, asserted via `.kind` only, comment says "the memory queue resumes it (#940)" (true for resume, false for visibility) — must move from the `'failed'` list to the `'hold'` assertions above it.

New tests (misuse-driven, since the issue has no "How we'll try to break it" section):

1. **`failure.js` (`refusal()`)** — `dashboard/test/failure.test.js`:
   - `action:'retry'` → `retryable:true` (the exact mismatch from the issue's evidence).
   - default/`'escalate'` → `retryable:false` unchanged (regression on the existing test at line 184-186).

2. **`merge.js` (`mergePrUnqueued` under memory pressure)** — extend `dashboard/test/merge_memory_guard.test.js:39-41`: assert the thrown payload also carries `retryable: true` when `memoryCheck` reports `queued:true`.

3. **`stillHeld()` pure-function edge cases** — new describe block in `dashboard/test/merge_order.test.js` (import `stillHeld`, `HOLD_UNTIL`):
   - `HOLD_UNTIL.MEMORY_PRESSURE === 'memory'`.
   - a `{until:'memory'}` hold is still held arbitrarily far in the future, with `notBefore` absent/null (no back-off clock drives it).
   - still held even when `pr`/`main` are `null`/`undefined` (misuse: no PR context available — must never throw or report "not held").
   - malformed hold (not an object, or an unknown `until`) still returns `false` — the existing guard clause must survive the new branch.

4. **End-to-end queue behavior (the ticket's own required test)** — new test in `dashboard/test/merge_queue.test.js`, mirroring the existing GATE_INFRA test (line 147) and the CI_PENDING "no second Approve" test (line 334):
   - Approve a PR whose `run()` returns a `MEMORY_PRESSURE` body (standing in for fake pressure). Assert: not in `failed`, still in `items`, `hold.until === 'memory'`, and `queue.view(repo).entries[url]` is `{queued:true, state:'waiting'}` — visible exactly like `OWNER_DECISIONS_UNBUILT`.
   - **Dependency failing / wrong-order attack:** call `queue.kick(repo)` (an unrelated trigger — a check finishing, main moving) while still "under pressure" and assert `run()` was *not* called again — a held memory PR must not be retried by anything except a fresh approve (no polling).
   - **"merges without a second approve":** flip `run()` to succeed, then call `queue.approve(repo, url, {by:'memory-queue'})` (the exact call `index.js` makes on the memory queue's own re-POST, never an owner click) and assert it merges.
   - **Concurrency / starvation attack:** with a second, unrelated, ready PR queued in the same repo, assert the memory-held PR does *not* block it — the ready one still becomes `next` and merges while the held one waits (proves the fix doesn't accidentally serialize the whole queue behind one memory hold).

## Decisions

None — the fix is fully determined by the existing `OWNER_DECISIONS_UNBUILT`/`GATE_INFRA` hold pattern and the issue's own "Done when" text; no open design choice needs the owner.

## Task List

1. `dashboard/webhook-server/merge_order.js`: add `MEMORY_PRESSURE: 'memory'` to `HOLD_UNTIL`, add `memory: 'waits for memory to free up'` to `HOLD_TEXT`, and add an unconditional-true branch for `until === 'memory'` in `stillHeld()` (with a short comment pointing at memory_guard's own resume, #845/#940), replacing the now-stale trailing comment on `HOLD_UNTIL`.
2. `dashboard/webhook-server/merge_queue.js`: in `drain()`'s `hold` branch, exclude `until === 'memory'` from the `notBefore` back-off computation (set `null` — no queue-owned timer; the hold only clears via a fresh `approve()`).
3. `dashboard/webhook-server/failure.js`: change `refusal()`'s `retryable: false` to `retryable: action === 'retry'`.
4. Update the two pre-existing wrong assertions in `dashboard/test/merge_queue.test.js` (lines 292 and 329) to expect `{kind:'hold', until:'memory'}`.
5. Add the new tests listed above to `dashboard/test/failure.test.js`, `dashboard/test/merge_memory_guard.test.js`, `dashboard/test/merge_order.test.js`, and `dashboard/test/merge_queue.test.js`.
6. Run the full JS test suite (`dashboard`) plus the targeted files, confirm green, and double-check `/merge-queue`'s snapshot shape is unaffected for every other existing hold code (GATE_INFRA, MAIN_RED, OWNER_DECISIONS_UNBUILT, CI_PENDING, etc.) by re-running `merge_queue.test.js` and `merge_order.test.js` in full.