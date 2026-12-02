## North-star fit

**Reuses, before adding anything new:**
- `lib/stamped.py` / `dashboard/electron/main/stamped.js` (marvin#1223) — the envelope (`host`, `hardware_uuid`, `generated_at`, `alive_at`, `tolerance_s`) already used by 4 other stamped files.
- `dashboard/electron/main/github_feed.js` + `dashboard/webhook-server/github_feed_writer.js` (marvin#954) — an event-driven, coalesced, single-writer cache of every registered repo's open PRs (`repos[repo].prs.value`) and board data (`repos[repo].board.value.{issues,prs,holdComments}`), already gated to run **only on the primary host** (`dashboard/webhook-server/index.js:516`, `isPrimaryHost()`). This already does what the ticket asks; it just isn't read by most callers yet.
- `dashboard/webhook-server/copy_route.js` + `dashboard/electron/main/peer_copy.js` (marvin#1223) — the GET `/copy/<name>` read-through a standby Mac already uses for 4 other files. Adding `github-feed` is a one-line `COPY_NAMES`/`COPY_PATHS` extension.
- `dashboard/electron/main/device_identity.js::isPrimaryHost/primaryDeviceId` (ADR 0032) — **already exists on the JS side**; `lib/machine_profile.py` has the matching `registry_id()`/`pull_only()`/`remote_macs()` but no primary-host concept yet — the real gap to close on the Python side.
- `lib/peer_care.py::WEBHOOK_PORT` (7878) and `ts_host(device_id)` — the existing, correct way to reach a peer's webhook server over Tailscale (already used for `/merge-history`).
- `lib/ticket_pipeline.py::_open_issues()` — the existing chokepoint `ticket_queue.build_queue`/`current_queue` and `rework_status.collect()` already call through; fixing it fixes all three for free.
- `lib/github_usage.py`'s existing `callers`/`_add_call` per-caller aggregation — the per-caller budget rides on data already parsed for Metrics.
- `bin/gh`'s existing `_State`/`gh-gate.json` lock and `_log()` — the per-caller budget is a small addition to state already tracked there.
- `boards.js::fetchBoardData`'s open-issue field list (`number,title,state,stateReason,labels,body,url,createdAt,updatedAt,closedAt`) is already a **superset** of what `ticket_pipeline._open_issues()` fetches (`number,title,labels,createdAt,updatedAt,body`) — confirmed by reading both. The feed's `board.value.issues` can serve `_open_issues()` directly; no new schema is needed.

**Why this is the simplest sufficient approach:** generalizing a proven, already-running producer/copy pattern to more readers is lower-risk than a new caching layer, and the dominant measured cost (ticket_queue, rework_status, the scan, and both Macs' dashboard board/PR views independently re-asking GitHub) is fixed by making them read data the primary's webhook writer already computed every ~20s, instead of recomputing it.

**Where it spends vs. saves:** spends one local file read per call (already-paid disk I/O) and, on a non-primary Mac, one short HTTP GET per cache-miss window; saves the bulk of the measured ~2,750 calls/30 min.

**Phone-OS / capability test:** pure infrastructure — no human-facing behavior change except "the dispatch queue doesn't stall for an hour when GitHub throttles it" (marvin#1458). Strictly more capable, never more passive. Runs on the primary (mac-mini-1, already the writer) and every reader Mac; north stars 1 and 5, as the ticket states.

**Correcting the ticket's own framing:** "feeds every other caller on every machine" reads as a literal single-producer model — and the code already implements exactly that (`isPrimaryHost()` gates whether the writer runs at all), so no correction is needed there. What *is* worth correcting is scope on *which* dashboard code this touches: the producer Mac's own dashboard (`boards.js`/`mr_repos.js`/`needs_you.js`) today calls `gh` directly too — it does **not** already read its own writer's output. That's the single largest line item in the ticket's own measurement ("Mini: dashboard app ~360") and must be in scope, not treated as a non-primary-only fix.

**Learning from two prior failed attempts on this ticket** (found on the abandoned worktree branch, commit `a4d3a89d`, "WIP backup by the cleanup sweep" — never reached a PR; comments show "must-fix issues" then "regressed"). Its design doc (reused almost verbatim above) was sound; its code had two concrete bugs I traced by reading the diff against the real files:

1. `lib/github_feed.py::_fetch_from_peer()` called `http://{hostname}:3141/copy/github-feed`. The real webhook server listens on **7878** (`lib/peer_care.py::WEBHOOK_PORT`). Port 3141 is wrong, so the peer tier always failed, and every cache miss fell through to self-fetch.
2. The self-fetch tier hardcoded `repo = "G-Eskayo/marvin"` regardless of what was asked, and wrote its own invented `{repos: {repo: {issues: {at, value}}}}` shape into the very file (`~/.claude/logs/github-feed.json`) that `github_feed_writer.js`/`github_feed.js` write/read as `{repos: {repo: {prs: {...}, board: {...}}}}`. On a Mac where `dashboard/electron/main/index.js`'s read gate was also widened (as planned) to use `createFeedSource()` on that same local file, this is a same-file schema collision: Python overwrites the shape the dashboard needs, so its next board/PR read throws `FeedError` ("repo isn't in the feed"). `open_prs()` was also just an alias of `open_issues()` — PRs misrepresented as issues. This is a plausible, concrete explanation for "regressed."

This plan avoids both: the new Python module reads the **existing** `{prs, board}` shape only, resolves the peer host/port via `peer_care.ts_host()`/`WEBHOOK_PORT`, and **never writes to `FEED_PATH`** from Python under any tier (see Decision `feed-fallback-persist`) — eliminating the collision at the root instead of mitigating it.

## Tests to write first

Mapped to "how we'll try to break it" plus misuse the ticket didn't spell out:

1. **30-minute measurement/regression**: a fixture replaying today's call pattern (N dashboard reads + N ticket_queue polls + N rework_status polls, same repo, one tolerance window) against a fake `gh`/feed asserts the real-call count drops to 1 per repo/kind, not N×3.
2. **Shared state stale or missing → one direct read, logged, not a stampede** (explicit AC): concurrent callers against a missing/expired local feed resolve to exactly one real fetch, logged by name.
3. **Peer-copy correctness (direct regression guard for bug #1 above)**: a test pins the peer fetch to `peer_care.WEBHOOK_PORT` (7878) and `peer_care.ts_host(primary_device_id())`; a wrong port/host must be impossible to reintroduce without failing this test.
4. **Producer offline → fallback, not a stampede** (explicit AC, marvin#458 pattern): `/copy/github-feed` unreachable (refused/timeout) → single coalesced, logged direct `gh` call across this Mac's own callers — independent of which Mac `scanner_role.py` currently treats as primary for dispatch.
5. **Dashboard still shows a new PR/ticket within 1 min via webhook, within 5 min without one** (explicit AC): non-regression test against `createGithubFeedWriter`'s existing coalescing, re-run after the envelope/gate changes.
6. **Bad/empty/huge/malformed input**: feed file missing, truncated, not JSON, a JSON array, over `copy_route.js`'s size cap, legacy (no stamp), or shaped correctly but missing `prs`/`board` for the requested repo, or `board.value.issues` not a list — each resolves to "miss," never a crash or wrong data.
7. **Schema-fidelity guard (direct regression guard for bug #2 above)**: feeding a real writer-shaped fixture through the new Python reader returns the same issues/PRs a JS reader would; a static/behavioral test asserts the module never calls a write function against `FEED_PATH`, and `open_prs()` never returns the same object as `open_issues()`.
8. **Each dependency failing**: GitHub itself refusing (existing `bin/gh` cooldown, unchanged) while the feed is fresh → reader uses the feed, never trips fallback; feed **and** GitHub both down → existing #1458 "queue unknown" behavior, not "empty."
9. **Repeats and concurrency**: two callers (ticket_queue + rework_status, or two threads/processes) racing on a stale/missing local file at once → exactly one real `gh` call, via the same coalescing-lock idiom `bin/gh`'s background slots already use.
10. **Wrong permissions / wrong machine**: the pull-only box's existing `feedOnlyGh`/`assertActsHere` path (ADR 0069) is unaffected — add `github-feed` to the existing parametrized `copy_route.js` test rather than a new one, so it can't be exempted from the loopback/Tailscale-only + GET-only check.
11. **Stale state**: a feed whose `generated_at`/`alive_at` is in the future (clock skew) is still flagged stale via `stamped.py`'s existing `future` handling, not treated as fresher.
12. **A person's mistake**: hand-edited/deleted feed file mid-read → the existing atomic temp+rename (`atomicWrite`) means a reader sees old-or-new, never half-written; this must stay true after the envelope change (additive-only).
13. **`bin/gh` per-caller budget**: one caller dominating a minute's calls → only it is flagged `over_budget`; a quiet minute → nobody flagged; the flag never turns into a refusal (existing `decide()` cooldown logic untouched).

All tests run against real file I/O, real `fcntl` locks, and a real loopback HTTP server for `/copy/` — not mocks of the gate or feed files, since those collaborators' rules are exactly what's being tested.

## Decisions

<!-- marvin:decisions -->
### feed-fallback-persist: should the tier-3 fallback (producer unreachable) ever write a local cache file?
- [ ] A: No — one coalesced, logged direct `gh` call per cache-miss window; nothing persisted (simplest; repeats the call once per tolerance window during a long outage)
- [ ] B: Yes, but to a separate Python-only path (e.g. `github-feed-fallback-cache.json`), never `FEED_PATH`, with its own short TTL

### caller-budget-rule: how should `bin/gh` define a caller's "share" and when does it count as over_budget?
- [ ] A: flat ceiling — any single caller over 50% of a minute's total background calls (once that minute's total exceeds a small floor, e.g. 5)
- [ ] B: per-caller fixed cap (e.g. 20 calls/min) regardless of others, configurable per known job name
- [ ] C: no automatic threshold yet — log each caller's per-minute count on every row; decide the threshold later from real data

### feed-tolerance: how stale can a Mac's local copy of `github-feed.json` get before a reader tries the next tier?
- [ ] A: 60s (matches the webhook's own ~20s change-detector cadence with margin)
- [ ] B: 120s (matches `peer_copy.js`'s existing `CACHE_MS` for the other four stamped files)
- [ ] C: 300s (matches `github_feed.js`'s own existing `STALE_MS` judgment for "the Mini isn't answering")
<!-- marvin:decisions -->

## Design

1. **Envelope**: `github_feed_writer.js`'s `emptyFeed`/`save()` gain flat `hardware_uuid`/`generated_at`/`tolerance_s` fields (additive; `prs`/`board` shape untouched), wired from `index.js` via the already-imported `defaultReadHardwareUuid()`.
2. **Copy route**: `copy_route.js` gains `'github-feed'` in `COPY_NAMES`/`COPY_PATHS`, reusing the existing allow-list/size/JSON-object checks as-is.
3. **Python primary-host twin**: `lib/machine_profile.py` gains `primary_device_id()` (first `kind: "desktop"` registry entry, mirroring `device_identity.js::primaryDeviceId`) and `is_primary_host()`; peer hostname/port resolution reuses `lib/peer_care.py::ts_host()`/`WEBHOOK_PORT` directly rather than new constants.
4. **`lib/github_feed.py`** (new, pure reader + one fallback, per Decision `feed-fallback-persist`): `read_feed(repo)` → local `FEED_PATH` if fresh (via `stamped.from_data`) → else `/copy/github-feed` on the primary via `ts_host`/`WEBHOOK_PORT` → else one coalesced, logged direct `gh issue list`/`gh pr list` call. `open_issues(repo)` reads `repos[repo].board.value.issues`; `open_prs(repo)` reads `repos[repo].prs.value` — the *existing* shape, no new keys.
5. **`lib/ticket_pipeline.py::_open_issues()`** tries `github_feed.open_issues(repo)` first; on a miss it falls back to today's direct call + retry/backoff, unchanged (keeps #1458's "queue unknown" behavior intact). `ticket_queue.py::_fetch_open` is replaced with the same feed-backed call, cut to its needed fields — confirmed `rework_status.collect()` needs zero changes (it already calls through `tp._unclaimed_ready_tickets`).
6. **Dashboard board/PR reads** (`boards.js`/`mr_repos.js`/`needs_you.js`, and `index.js`'s read gate): try the existing `createFeedSource()` (already built for the pull-only box) before falling back to a direct `gh` call, on **every** Mac — including the primary, whose own dashboard today bypasses its own writer's output (the Mini's measured ~360 calls). Write/action rules (`assertActsHere`, `canMergeHere`) stay exactly as today.
7. **`bin/gh` per-caller budget**: a rolling window in `gh-gate.json` (per Decision `caller-budget-rule`); `_log()` rows gain `over_budget` when set — observability only, never a refusal (distinct from the existing cooldown). `lib/github_usage.py`'s existing `callers` aggregation surfaces a repeatedly-over-budget caller as a Health row.
8. **CONTEXT.md** update: record the generalization under the existing #1223/#954 sections, and the new `over_budget` log field under `bin/gh`'s own section.

## Task List

1. Add flat stamp fields to `github_feed_writer.js`'s `emptyFeed`/`save()`; extend `copy_route.js`'s `COPY_NAMES`/`COPY_PATHS` with `github-feed`; extend its existing parametrized allow-list test.
2. Add `lib/machine_profile.py::primary_device_id()`/`is_primary_host()`.
3. Write `lib/github_feed.py`: `read_feed(repo)` (local → peer-via-`peer_care` → one coalesced, logged fallback per Decision `feed-fallback-persist`), `open_issues(repo)`, `open_prs(repo)`, freshness via `stamped.from_data` per Decision `feed-tolerance`.
4. Wire `lib/ticket_pipeline.py::_open_issues()` and `lib/ticket_queue.py::_fetch_open` through the feed, with the existing direct-call path kept as fallback; verify `rework_status.py` needs no changes.
5. Wire `boards.js`/`mr_repos.js`/`needs_you.js` and `index.js`'s read gate to try `createFeedSource()` first on every Mac (not only pull-only), falling back to direct `gh` on a miss; add a regression test that the pull-only box's behavior is an unaffected strict superset.
6. Add the per-caller rolling-window tracking and `over_budget` log field to `bin/gh` per the chosen `caller-budget-rule`; extend `lib/github_usage.py`'s aggregation to surface it as a Health row.
7. Write all tests listed above (`lib/tests/test_github_feed.py`, `lib/tests/test_gh_gate.py` additions, `dashboard/test/copy_route.test.js`/`github_feed_writer.test.js` additions).
8. Run the real before/after measurement the ticket's verification step requires: watch `~/.claude/logs/gh-calls.jsonl` on both Macs for 30 minutes, confirm under 500 calls and 0 secondary-limit refusals over a normal working hour.
9. Update `CONTEXT.md`'s #1223/#954 sections and `bin/gh`'s docstring per Design point 8.