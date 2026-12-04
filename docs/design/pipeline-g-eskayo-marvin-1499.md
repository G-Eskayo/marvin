## North-star fit

**Reuses before adding anything new:**
- `lib/ticket_pipeline.py::_open_issues()` (`lib/ticket_pipeline.py:133`) is already the one chokepoint both `ticket_queue.current_queue()` (via `tp._unclaimed_ready_tickets`) and `rework_status.collect()` (`tp._open_issues(r)` directly, `lib/rework_status.py:116`) funnel through. Fixing this one function fixes both callers named in the ticket for free — `rework_status.py` needs **zero** code changes; it already calls `tp._open_issues`.
- `dashboard/electron/main/github_feed.js` + `dashboard/webhook-server/github_feed_writer.js` (marvin#954) already produce `~/.claude/logs/github-feed.json` — an event-driven (ETag-watch-triggered, no new timer), per-repo cache of each board repo's open+closed issues and PRs — on the primary Mac only (`isPrimaryHost()` gate, `dashboard/webhook-server/index.js:516`). Its `board(repo).issues` fields (`number,title,state,stateReason,labels,body,url,createdAt,updatedAt,closedAt`) are already a superset of what `_open_issues` needs (`number,title,labels,createdAt,updatedAt,body`) — reading it is a straight substitute, not new infrastructure.
- `lib/scanner_role.py::check_primary()`/`_primary_device()`/`is_primary()` (marvin#458's primary/standby pattern, explicitly named in the ticket) already does exactly the "ask the primary over SSH for its file, fall back if unreachable" dance for `ticket-scan-heartbeat.json`. The same idiom, pointed at `~/.claude/logs/github-feed.json`, is this ticket's "standby reads the producer" requirement — no new transport.
- `task_dispatch.SSH_OPTS` / `_tailscale_online_hosts()` — the SSH mechanics `check_primary()` already uses.
- `lib/model_cache.py::ensure()`'s per-key `open(lock, "a"); fcntl.flock(..., LOCK_EX)` idiom — the existing single-flight pattern for "coalesce concurrent callers into one real fetch, cache briefly" that this ticket's "ten callers in that window still make one read" criterion needs.
- `lib/tests/conftest.py`'s per-module autouse isolation fixtures (`_isolate_job_events`, `_isolate_launch_log`, `_isolate_board_registry`, etc.) are the established pattern for keeping a new module's real `~/.claude/...` path out of tests — a new `_isolate_github_feed` fixture follows the same shape.

**Why this is the simplest sufficient approach:** everything needed already exists in two separate places (a JS-side producer, a Python-side primary/standby precedent) — this ticket is wiring, not new infrastructure. It deliberately does **not** touch the JS side, `bin/gh`, or `copy_route.js`'s HTTP `/copy/<name>` mechanism (that would require adding a 5th stamped name and is squarely #1500/#1498/#1501 territory, and is also exactly the kind of larger, cross-cutting diff that sank #1463 three times). Reusing `scanner_role`'s SSH-cat pattern instead of extending the HTTP peer-copy route keeps this change 100% on the Python side.

**Where it spends vs. saves:** spends one local JSON cache file + one small lock file per repo on a cache miss (disk only), and occasional SSH round-trips from the standby Mac to the primary (bounded by a short TTL). Saves the bulk of `ticket_queue`'s and `rework_status`'s ~350 `gh` calls/30 min measured in the parent ticket, replacing N independent `gh issue list` calls with 0 (reading the already-fresh local feed on the primary) or 1 shared read per repo per TTL window (on the standby, or when the feed itself is stale).

**Phone-OS / capability test:** pure infrastructure, no behavior a person feels except "the pipeline doesn't stall for an hour when GitHub throttles it." North star 1 (fewer calls, same information) and 5 (no machine overloaded by its own polling) apply directly, as the ticket states.

**Prior-attempt note:** the parent ticket (#1463) failed code review 3 times as one combined change and was split 2026-12-02 into #1498/#1499/#1500/#1501. The only surviving trace of that work is a backup branch (`backup/pipeline/g-eskayo/marvin#1463-20261202`) with a design doc; I've reused its "which existing pattern" analysis (confirmed still accurate against current `main`) but cut its scope down hard to only what #1499 asks for — no `bin/gh` budget, no `copy_route.js`/dashboard changes, no stamp-envelope rework of `github-feed.json` — to keep this diff small and reviewable.

## Design

**New `lib/github_feed.py`** (Python twin of the read-only half of `github_feed.js`, scoped to what `_open_issues` needs):
- `FEED_PATH = ~/.claude/logs/github-feed.json`, `STALE_S` (Decision below) — mirrors `readFeed`/`feedAge` from the JS module: age = `now - alive_at`, clamped to ≥ 0 for clock skew; local file's own mtime is the "copied at" signal exactly as the JS version uses it.
- `read_local_feed(path=FEED_PATH) -> dict | None`: never throws (missing/unreadable/non-object → `None`), matching `stamped.py`'s and `github_feed.js`'s "never throws" contract.
- `_issues_from_board(feed, repo) -> list[dict] | None`: `feed["repos"][repo]["board"]["value"]["issues"]` filtered to `state == "OPEN"`, or `None` if the repo or the shape isn't there.
- `_peer_feed(run=subprocess.run) -> dict | None`: only called when this machine is not primary (`scanner_role.is_primary(machine_profile.registry_id())`); reuses `scanner_role._primary_device()` + `task_dispatch._tailscale_online_hosts()` exactly as `check_primary()` does, then `ssh <SSH_OPTS> <host> 'cat "$HOME/.claude/logs/github-feed.json"'` with a timeout, `json.loads` the stdout; any failure (unreachable, non-zero exit, bad JSON) → `None`. Injectable `run` for tests, same convention as `scanner_role.check_primary`.
- `open_issues(repo, direct_fetch, *, now=None) -> list[dict] | None`:
  1. Local feed fresh and has this repo → return its open issues (zero calls).
  2. Not primary → try `_peer_feed()`; if fresh and has this repo → return its open issues (one SSH round trip, cached below).
  3. Otherwise → `_fallback(repo, direct_fetch, now)`: the coalesced, cached, logged last resort.
- `_fallback(repo, direct_fetch, now)`: per-repo lock file + cache file under `~/.claude/logs/github-feed-fallback/<sanitized-repo>.json` (+ `.lock`), same `fcntl.flock` idiom as `model_cache.ensure()`. Under the lock: if the cache entry is within `FALLBACK_TTL_S` (= `STALE_S`, same Decision), return its cached `(issues, reason)` without calling `direct_fetch`; otherwise call `direct_fetch()` once, log one line naming the repo and why (local feed miss/stale, peer unreachable/stale, or both), write the result (even `None`, with its reason) to the cache, and return it. This is what makes "ten callers in that window still make one read" true across separate process invocations, not just within one.
- `direct_fetch` is **injected by the caller**, not implemented inside `github_feed.py` — see below.

**`lib/ticket_pipeline.py`**: rename the body of today's `_open_issues` (lines 133–156, retry/backoff/`_UNREADABLE` bookkeeping unchanged) to a private `_direct_open_issues(repo) -> tuple[list[dict] | None, str | None]` (issues, failure reason — same `why` text already computed, just returned instead of only stashed in `_UNREADABLE`). The public `_open_issues(repo=REPO)` becomes:
```python
def _open_issues(repo: str = REPO) -> list[dict] | None:
    issues, why = github_feed.open_issues(repo, lambda: _direct_open_issues(repo))
    if issues is None and why:
        _UNREADABLE[repo] = why
    else:
        _UNREADABLE.pop(repo, None)
    return issues
```
This keeps `subprocess.run` for the real `gh` call physically inside `ticket_pipeline.py`, so every existing test that does `monkeypatch.setattr(tp.subprocess, "run", ...)` against `_open_issues`/`_unclaimed_ready_tickets` keeps working unchanged (they'll just be exercising the `direct_fetch` path through `github_feed`'s tier-3 fallback, which is correct: in a test sandbox with no feed file and no primary/registry data, tiers 1–2 miss cleanly and it falls straight through).

**`lib/ticket_queue.py`**: `_fetch_open(repo)` currently makes its own separate `gh issue list --json number,title,labels` call. Replace its body with `return ticket_pipeline._open_issues(repo) or []` — cut to the fields `running_tickets` actually reads (`number`, `title`); the extra fields `_open_issues` returns are harmless. This removes `ticket_queue.py`'s second independent call site entirely.

**`rework_status.py`**: no code change — it already calls `tp._open_issues(r)` (line 116).

**New `lib/tests/conftest.py` fixture** `_isolate_github_feed` (autouse): monkeypatches `github_feed.FEED_PATH` and the fallback cache/lock directory to `tmp_path_factory` dirs, same shape as the existing `_isolate_job_events`/`_isolate_launch_log`/`_isolate_board_registry` fixtures, so no test touches the real `~/.claude/logs/github-feed*`.

## Tests to write first

Mapped to the ticket's "How we'll try to break it" plus misuse it didn't spell out:

1. **Shared state fresh → zero calls**: a fixture `github-feed.json` with a fresh `alive_at` and this repo's board data → `github_feed.open_issues(repo, direct_fetch)` returns the filtered OPEN issues and `direct_fetch` is never called (assert via a call-counting stub).
2. **Shared state stale/missing → one direct read, logged, not one per caller** (explicit AC): ten sequential/concurrent calls to `_fallback` against a missing or expired cache resolve to exactly one invocation of `direct_fetch` (a thread pool or repeated calls sharing the same tmp cache dir), and a log line names the repo.
3. **The producing Mac offline → the standby's state is used, callers don't each poll** (explicit AC, marvin#458): `_peer_feed` with `run` faking `ssh` unreachable (non-zero exit / timeout) → falls to `_fallback`; with `run` returning a valid fresh feed over "ssh" → used directly, and a second call within the TTL doesn't call `run` again (cached).
4. **Queue order and rework list match a direct read** (explicit AC, fixture comparison): build one fixture feed and one equivalent direct-`gh`-shaped fixture with the same underlying tickets; assert `ticket_queue.build_queue(...)`/`rework_status.collect(...)` (through `_unclaimed_ready_tickets`) produce byte-identical output from either source.
5. **30-minute measurement drops** (explicit AC): not a unit test — a measurement step in the task list (replay-based call counting isn't meaningful here since the real fix is "fewer calls," not deterministic replay; this is a live before/after check against `~/.claude/logs/gh-calls.jsonl` on both Macs, per the parent ticket's own verification method).
6. **Bad/empty/huge/malformed local feed**: missing file, truncated JSON, a JSON array instead of an object, `repos` not an object, a repo present but `board.value` missing/malformed → every case is a clean miss (falls through), never a crash.
7. **Repo absent from the feed** (a project not yet on the board registry): clean miss, falls to `_fallback`, same as missing feed.
8. **Each dependency failing**: local feed stale AND peer unreachable AND `direct_fetch` itself returns `(None, "rate limit")` → `open_issues` returns `None` with that reason, and `ticket_pipeline._UNREADABLE[repo]` is set (preserving `queue_summary`'s "queue unknown" behavior, #1458) — not treated as "zero open tickets."
9. **Repeats and concurrency**: two processes (simulated via two independent lock/cache instances pointed at the same tmp path) racing on the same repo's stale cache → exactly one real `direct_fetch`, verified by a `fcntl`-respecting fake.
10. **Clock skew**: `alive_at` in the future → age must not go negative and must not count as "fresher than it is" (treated the same as the JS module's existing `Math.max(0, ...)` rule).
11. **A person's mistake**: hand-editing/truncating the fallback cache file mid-read → `json.loads` failure on the cache is treated as a miss (re-fetch), never a crash; writes are atomic (temp file + rename in the same dir, matching `atomicWrite`'s existing rationale) so a reader never sees a half-written cache.
12. **Wrong machine / is-primary correctness**: on a machine where `scanner_role.is_primary(...)` is true, `_peer_feed` is never called at all (no SSH attempted), even if the local feed is stale — it goes straight to `_fallback`'s direct read.
13. **`ticket_queue._fetch_open` and `rework_status.collect()` integration**: existing `test_ticket_queue.py`/`test_rework_status.py` tests keep passing unmodified where they already inject `ready`/`fetch`; add one new test per file that goes through the real `ticket_pipeline._open_issues`/`github_feed.open_issues` path (monkeypatching `tp.subprocess.run` as today's tests already do) to prove the wiring, not just the pure logic.
14. **Existing `test_ticket_pipeline.py` regression**: all current `test_unclaimed_ready_tickets_*` tests (monkeypatching `tp.subprocess.run`) must still pass unmodified — proves the refactor didn't change the public contract of `_open_issues`/`_unclaimed_ready_tickets`.

All tests run against real file I/O and real `fcntl` locks in `tmp_path`, never mocks of the lock/cache mechanism itself, per the "test against the real collaborator" rule — only the GitHub-facing edges (`gh`, `ssh`) are faked, and real `gh`/`ssh` is additionally blocked by the suite-wide `_no_real_github`-style fixtures.

## Decisions

<!-- marvin:decisions -->
### feed-staleness: how old can the local github-feed.json (or a peer-fetched copy) get before ticket_queue/rework_status stop trusting it and fall back to a direct read?
- [ ] 60s (matches the webhook's own ~20s change-detector cadence with margin; most responsive, most fallback reads if the writer hiccups)
- [ ] 120s (a middle ground; matches `peer_copy.js`'s existing `CACHE_MS` used for the other four stamped files)
- [ ] 300s (closest to `github_feed.js`'s existing `STALE_MS`-derived "the Mini isn't answering" judgment, scaled down from its 10-minute ceiling; fewest fallback reads, slowest to notice a dead writer)

<!-- marvin:decisions -->

(The same value doubles as the fallback cache's TTL — how long one direct-read result is shared across callers once the feed is judged stale — so one answer settles both knobs; I did not add a second question for that since it's an implementation detail riding on the same number, not a separate product choice.)

## Task List

1. Write `lib/github_feed.py`: `read_local_feed`, `_issues_from_board`, `_peer_feed` (reusing `scanner_role._primary_device()`/`is_primary()` + `task_dispatch.SSH_OPTS`/`_tailscale_online_hosts()`), `_fallback` (per-repo `fcntl` lock + cache file, atomic write), and the public `open_issues(repo, direct_fetch, now=None)` tying the three tiers together, using the staleness value from the Decisions answer above.
2. Add the `_isolate_github_feed` autouse fixture to `lib/tests/conftest.py`, pointing `github_feed.FEED_PATH` and its fallback cache/lock directory at `tmp_path_factory` dirs.
3. Refactor `lib/ticket_pipeline.py`: rename the existing retry/backoff body of `_open_issues` to `_direct_open_issues(repo) -> (issues, why)`; rewrite the public `_open_issues(repo=REPO)` to call `github_feed.open_issues(repo, lambda: _direct_open_issues(repo))` and preserve `_UNREADABLE` bookkeeping exactly as today.
4. Replace `lib/ticket_queue.py::_fetch_open` with a thin call through `ticket_pipeline._open_issues(repo)`, cut to the fields `running_tickets` uses; confirm `rework_status.py` needs no edits.
5. Write `lib/tests/test_github_feed.py` covering items 1–12 of the tests-first list above.
6. Add the integration tests from item 13 to `lib/tests/test_ticket_queue.py` and `lib/tests/test_rework_status.py`; run the full existing `lib/tests/test_ticket_pipeline.py` suite to confirm item 14 (no regressions).
7. Run the full Python test suite (not just the touched files) per the "full suites before a hand-merge" rule.
8. Do the real 30-minute before/after measurement from `~/.claude/logs/gh-calls.jsonl` on both Macs that this ticket's own verification step requires, confirming `ticket_queue`'s and `rework_status`'s call counts drop.
9. Update `CONTEXT.md`'s `github_feed.js`/#954 section (or add a short note) recording that `ticket_queue`/`rework_status` now read the same feed on the Python side, with the staleness/TTL value decided above, and that the dashboard's own JS-side gating, `bin/gh`'s budget, and ETag reads are explicitly out of scope here (tracked as #1500, #1498, #1501).