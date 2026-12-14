All confirmed. I have everything needed to write the plan.

## North-star fit

**Reuses before adding anything new** (verified against current `main`, all files read directly):
- `GET /merge-queue` / `GET /merge-history` route shape (`dashboard/webhook-server/index.js:217-231`) — `GET /inflight` is the same one-liner, serving `createInflightStore().read()` (`merge_progress.js:42`, already constructed at `index.js:397`).
- `GET /merge-progress` + `createLiveMerges` (`index.js:280-284`, `merge_stage_relay.js:49-61`) — already answers `{ merge: { url, progress, machine, at } }` for a single PR and keeps a *finished* entry for a late reader; this is exactly what a dropped-stream follow needs to ask.
- `mergeOps.adopt()` / `mergeOps.notice()` (`merge_ops.js:64-76,105`) — already exist and already used by `catchUpMerges` (`merge_ops.js:166`); reused verbatim for `onProgress`/`onLostContact` instead of adding new op states.
- `getJson` fetch-with-timeout helper, already written (currently module-private) in `merge_failover.js:91-95` — export it and reuse it for the new probes instead of a second copy.
- The bounded-wait-with-no-event idiom already sanctioned and categorized in the polling guard (`webhook-server/merge.js`'s `mergeableNow`, `'timeout-loop'`) — the new client-side follow loop copies that idiom and that allowlist category.
- The debounce exception the guard already grants with **no** allowlist entry (`polling_guard.test.js:209-213`, `clearTimeout`+`setTimeout` reset) — the dead-socket watchdog is written as a true debounce (reset on every byte received), not a one-shot timer.
- `Object.values(progress.stages).find(s => s?.state === 'failed')?.detail`, the exact failed-stage lookup `mergeOps` already uses at `merge_ops.js:56` — reused for turning a polled snapshot into a result.

This repeats and verifies the design GitHub PR #1562 (open, `pipeline/g-eskayo/marvin#808`) already built and got through code review (11/11 must-fix findings fixed in commit `a514b043`, 9377/9382 tests passing, 5 pre-existing unrelated pytest failures). I diffed that PR against the current worktree file-by-file: `approve_stream.js`, `merge_ops.js`, `merge_failover.js`, `approve_flow.js`, `merge_progress.js`, `webhook-server/index.js`, and `approve_stream.test.js`/`merge_failover.test.js` all still read byte-for-byte as the diff's base ("`-`") side — the implementation still applies cleanly. Only two files drifted independently since: `CONTEXT.md`'s surrounding prose (issue-list bodies section) and `polling_guard.test.js`'s `ALLOWLIST` entries for `gh_watch.js`/`index.js` changed line content on `main` — matching the "PR #1562 now conflicts with main" bot comment. Nothing else needs a redesign; this plan carries the same implementation forward with the two drifted spots re-anchored to current content.

**Why this is the simplest sufficient approach:** no new card/op state — every outcome (`merged`, `reengaged`, the existing `interrupted`) already has a handled branch in `approve_flow.js`. One bounded client-side poll loop, using the guard's existing exception for "no event exists once an HTTP stream has died."

**Where it spends/saves:** zero added cost on a healthy connection; a ~10 s keepalive ping only while a merge is actively streaming; a few bounded loopback/Tailscale-only GETs only once a connection has actually dropped, capped at the same 45-minute `DEFAULT_MAX_MERGING_MS` limit `mergeOps` already uses.

**Phone-OS / capability fit:** a dropped connection recovering its real state instead of asking the user to guess is north star 2's "reliable through interruption," and removes a false "click Approve again" prompt — the user ends up more informed, never more passive.

**Machine:** runs inside the existing Electron dashboard processes (both Macs) and the existing merge webhook-server — no new service.

## Decisions

None — every parameter is dictated by the ticket text (30 s dead-socket detection), already-established convention (5 s poll / 3 s probe timeout matching `mergeableNow`'s 6×5 s; 10 s keepalive as half the 30 s threshold), or direct reuse cited above. No genuine fork of approach remains for the owner to pick, so no `<!-- marvin:decisions -->` block is included.

## Tests to write first

All in `dashboard/test/`, using the real `approveResponder`/HTTP-server pattern `approve_stream.test.js` already uses (never mocking the protocol):

1. **Merge finishes while disconnected** (ticket Attack 1) — drop the stream after one event; fake `/merge-progress` answers on the first probe with `outcome:'merged'` → resolves `{merged:true}` at once. Repeat with `outcome:'failed'` and a stage `state:'failed'` → resolves `{merged:false, reengaged:null, followed:true, reason:<real stage detail>}`.
2. **Still running, found by polling** — drop the stream; `/merge-progress` has no outcome for 1–2 polls (`onProgress` fires each time), then gets one → resolves with the real result; `onLostContact` fires exactly once.
3. **Webhook truly restarted** — drop the stream; `/merge-progress` returns `{merge:null}`, `/inflight` returns `{}` → resolves the existing `{interrupted:true, reason:'...Approve again.'}`, same wording as today, at once (not after the 45 min bound).
4. **`/inflight` itself unreachable** (ticket Attack 2) — `/merge-progress` empty, `/inflight` throws/refuses every attempt within the bound → falls back to `interrupted`, never throws, never hangs past the bound.
5. **Malformed/misuse probe answers** — `/merge-progress`/`/inflight` answer 200 with non-JSON, or JSON that isn't an object (`42`, `null`, `[]`) → treated as "nothing confirmed," never a thrown `TypeError`.
6. **Stale attempt id** — while following, `/merge-progress` reports an outcome under a different attempt `id` than the one seen before the drop → not mistaken for this call's result; falls through safely at the bound. Also: dropped before the first event (no attempt id yet) with an entry older than the request is ignored.
7. **Half-open socket / debounce proof** — headers received, one event, then silence past `deadSocketMs` with a short injected value → watchdog fires, follow starts. Second case: periodic ping/progress events keep arriving faster than `deadSocketMs` → watchdog never fires.
8. **Watchdog armed only on the streamed path** — an older webhook's plain-JSON response (silent until the merge ends) never triggers a "Lost contact" notice.
9. **Existing `'webhook restart mid-merge...'` test updated** — inject fast test-timing options, re-assert it still ends `interrupted:true` with the same reason text and the same `ops.interrupt(PR)` stage snapshot (common case unchanged in outcome, just no longer premature).
10. **Keepalive ping** (`approveResponder`) — a `{type:'ping'}` line is written on an interval while streaming; stops the instant `result()` fires or the socket closes (no dangling interval); `approveMrStream`'s parser silently ignores `type:'ping'`, while it still resets the watchdog.
11. **`merge_failover.test.js` regression** — `dropping`/`merging`/the inline handlers each get a method/path guard so they answer the new `GET /merge-progress`/`GET /inflight` probes instead of throwing on `JSON.parse('')`; re-run the existing `#766` interrupted-merge-retry `describe` block unmodified, asserting unchanged outcomes.
12. **`merge_ops.js` cross-file constant** — `createMergeOps()`'s default `maxMergingMs` equals the exported `DEFAULT_MAX_MERGING_MS`, and `approve_stream.js`'s `followMaxMs` default imports the same constant (not a duplicated literal).
13. **`polling_guard.test.js`** — run `checkAllowlist` after the two new `ALLOWLIST` entries are added, with the entry counts verified against the actual diff (this is what broke three earlier attempts: a miscounted `setInterval`/`timeout-loop` entry).
14. **Regression-only, unmodified**: `merge_gate_progress.test.js`'s existing webhook-restart/`takeInterruptedMerges` block — nothing about the in-flight *store* changes, only a new read-only route in front of it.

## Task List

1. Export `getJson` from `dashboard/electron/main/merge_failover.js:91` (drop the leading nothing — just add `export`) for reuse by the new probes.
2. Export `DEFAULT_MAX_MERGING_MS = 45 * 60_000` from `dashboard/electron/main/merge_ops.js:15`; use it as `createMergeOps`'s default param (replacing the inline `45 * 60_000` literal).
3. Add `GET /inflight` to `dashboard/webhook-server/index.js`, next to the `/merge-queue`/`/merge-history` block (~line 217-231), serving `inflight.read()` (already constructed at `index.js:397`).
4. Add one keepalive `setInterval` to `approveResponder` in `dashboard/webhook-server/merge_progress.js:304-322` (`APPROVE_KEEPALIVE_MS = 10_000`; `{type:'ping'}` ndjson lines; started on the first `event()` write, cleared on `result()` and on the response's own `close`). Add exactly **one** `polling_guard.test.js` `ALLOWLIST` entry for this file (`interval: [1, '...']`), inserted at its current alphabetical slot (after `webhook-server/gh_watch.js`'s updated entry, line ~45) — recount against the real diff before writing the number.
5. Fix `dashboard/test/merge_failover.test.js`'s `dropping`, `merging`, and the inline "network blip" handler to guard non-POST requests (and empty bodies) before `JSON.parse(raw)`, so they answer the new GET probes safely.
6. In `dashboard/electron/main/approve_stream.js`:
   - Add `DEAD_SOCKET_MS = 30_000`, `FOLLOW_POLL_MS = 5_000`, `FOLLOW_PROBE_TIMEOUT_MS = 3_000`; import `DEFAULT_MAX_MERGING_MS` from `./merge_ops.js` as `followMaxMs`'s default.
   - Implement the dead-socket watchdog as a true debounce (reset on every `res` `'data'` chunk and on the initial response), armed only on the ndjson/streaming path.
   - Implement `followedOutcome(answer, {attemptId, since})` using `Object.values(progress.stages).find(s => s?.state === 'failed')?.detail` for the failure-reason lookup (matching `merge_ops.js:56` exactly — this is the bug that sank the earlier `resultFromProgress` attempt).
   - Implement `followAfterDrop()`: bounded loop (injectable `sleep`/`now`) probing `GET /merge-progress?url=` then `GET /inflight`, resolving on a found outcome, calling `onProgress` while still running, falling through to the existing `interrupted` wording once `followMaxMs` is exhausted or both probes consistently find nothing for this PR.
   - Route every loss-of-contact path (watchdog fire, `end`, `aborted`, `error` mid-stream) through one `lostContact()` that destroys the dead socket/request, calls `onLostContact()` once, then `followAfterDrop()` — never more than one follow per request.
   - Add one `polling_guard.test.js` `ALLOWLIST` entry for this file's bounded `followAfterDrop` loop only (`'timeout-loop': [1, '...']`), inserted at its alphabetical slot under "Main process" (~line 37-38) — the watchdog itself needs no entry (debounce exception).
7. Wire `onProgress` → `mergeOps.adopt(url, progress)` and `onLostContact` → `mergeOps.notice(url, 'Lost contact with the Mac mini; checking whether the merge is still running')` into both `send(...)` call sites in `dashboard/electron/main/approve_flow.js:94,100`.
8. Update `CONTEXT.md`'s current "Merge progress" bullet (now at line 915-921, text drifted from PR #1562's base — re-anchor against the live text, not the stale diff) to describe the follow-then-fallback behavior and the 30 s keepalive-backed dead-socket detection, replacing "...a webhook restart drops it, which reads as 'interrupted' at once...".
9. Run the full dashboard test suite (not just touched files), and specifically confirm `polling_guard.test.js` passes with the exact counts added — the point where the last three attempts broke.
10. Capture PR screenshots at 900 px and 1440 px (via `marvin-show`) of the transient "Lost contact… checking…" card state, per the ticket's acceptance criterion that anything visible pins screenshots.