## North-star fit

**Reuses:** the existing marvin#1223 stamped-copy pattern end-to-end rather than inventing a new cache mechanism:
- `lib/stamped.py` (`stamp`/`write`/`read`/`from_data`) for the envelope, age and staleness math — the exact tolerance/freshness check the ticket calls "freshness limit".
- `lib/scanner_role.py:is_primary` for "which Mac produces this fact" — the same primary/standby concept marvin#458 already built for scan ownership, not a new role system.
- `lib/brief_fallback.py:read_remote` for the cross-machine read itself — it already does "ssh cat a $HOME-relative path on the primary, fail closed to None on any error", auto-discovering the primary's Tailscale host via `machine_profile.remote_devices()`. No new SSH code.
- `lib/ticket_pipeline.py:_scan_lock`, generalized (it already takes `path`/`timeout_s`), for serializing concurrent misses into one real read.
- `lib/ticket_pipeline.py:_open_issues` stays the *one* function every caller (the scan itself, `ticket_queue.py`, `rework_status.py`) already goes through — I make that single function cache-aware rather than adding a parallel path, and delete `ticket_queue.py`'s own duplicate `gh issue list` call (`_fetch_open`) in favor of calling it.

**Simplest sufficient approach:** no new HTTP surface (the JS `/copy/` route is a separate, deliberately-narrowed-to-four-names mechanism for the dashboard app; adding a GitHub-issues entry there would touch JS infra this ticket doesn't own and duplicate what SSH `cat` already does for Python readers, per `brief_fallback.py`/`scanner_role.py`'s own precedent). A per-repo stamped JSON file under `~/.claude/logs/open-issues/<repo>.json`, read-through by the one function every caller already calls, is the minimum that satisfies every acceptance bullet.

**Where it saves/spends:** cuts the two measured waste sources directly — same-machine duplication (the scan, `ticket_queue.py` and `rework_status.py` each calling `gh issue list` separately) collapses to one real fetch per freshness window; cross-machine duplication (the laptop re-fetching what the Mini just fetched) becomes one SSH `cat` of a small JSON file instead of a GitHub API call. Spends: one extra `stat`/read of a small local file per call when the cache is warm, and one SSH round-trip (already paid elsewhere, e.g. `scanner_role.check_primary`) when the standby's local copy is stale — both far cheaper than a GitHub call under the secondary rate limit that's actually failing today.

**Phone-OS direction:** N/A directly — this is pipeline plumbing, not user-facing, but it strengthens north star 5 (every machine working, none overloaded/refused) by removing one more cause of both Macs getting rate-limited together.

**Leaves the user more capable or passive:** neither — Gil never touches this path; it only removes waste behind a dashboard view he already has.

## Design

`lib/ticket_pipeline.py`'s `_open_issues(repo)` becomes the single cache-aware read:

1. **Local check:** `stamped.read(cache_path(repo), default_tolerance_s=OPEN_ISSUES_TOLERANCE_S)`. If not `.missing` and not `.stale` → return `copy.value["issues"]` directly. No lock, no `gh`, no SSH.
2. **Stale/missing:** acquire a short-timeout flock (new path, reusing `_scan_lock`'s existing `path=`/`timeout_s=` parameters) scoped per repo, so concurrent callers queue behind one winner. Re-check the local cache once inside the lock (another caller may have just refreshed it).
3. Still stale/missing:
   - **This machine is primary** (`scanner_role.is_primary(machine_profile.registry_id())`): do the existing retry-based `gh issue list` fetch. On success, `stamped.write(cache_path(repo), {"issues": issues}, tolerance_s=OPEN_ISSUES_TOLERANCE_S)` (write failure is logged and swallowed — a fetched answer is still returned even if it can't be cached), log once, return. On failure: unchanged (`_UNREADABLE`, return `None`).
   - **Standby:** try the primary's copy of the *same* cache file over SSH via `brief_fallback.read_remote` (path auto-inferred from the local cache path, matching `_infer_remote_path`'s existing `$HOME/…` convention) + `json.loads` + `stamped.from_data(..., default_tolerance_s=OPEN_ISSUES_TOLERANCE_S)`. If fresh: write that exact payload into our own local cache (so a second near-simultaneous standby caller doesn't also SSH) and return its issues, logged once. If the peer is unreachable, unparsable, or itself stale (producing Mac offline/behind): fall through to the **same real-fetch branch primary uses** — the standby becomes the producer of record for itself, satisfying "the standby's state is used" without ever polling GitHub more than once per stale window.
4. Release the lock.

`OPEN_ISSUES_TOLERANCE_S = 300` (5 min) — chosen to match the freshness bar the parent PRD (#1463) already set for this class of data ("shows a new ticket/PR... within 5 minutes without a webhook"), not a new number pulled from nowhere.

`lib/ticket_queue.py:_fetch_open` stops running its own `gh issue list` and instead calls `ticket_pipeline._open_issues(repo)` (raising if it returns `None`, to preserve `running_tickets`'s existing try/except contract) — removing the last independent GitHub-call site in this ticket's scope. `rework_status.py:collect` already calls `tp._open_issues(r)`; it needs no code change, only benefits.

`lib/tests/conftest.py` gets one more autouse isolation fixture (matching `_isolate_board_registry`'s pattern) pointing the new cache directory at a tmp path, so no test touches `~/.claude/logs/open-issues/` on the real machine.

## Tests to write first

Against the ticket's "How we'll try to break it", plus added misuse cases:

1. **Freshness limit → one direct read, logged, shared by concurrent callers** (bullet 1): a fresh cache serves repeat calls with zero `gh`/SSH calls; a stale/missing cache triggers exactly one real fetch even when ten calls arrive concurrently (threads sharing the lock file, mirroring `test_two_scanners_claiming_one_ticket_never_both_win`'s pattern) — assert `len(calls) == 1`.
2. **Producing Mac offline → standby's own state is used, no per-caller polling** (bullet 2): standby with an unreachable/erroring SSH (`run` raises / returns non-zero / times out) falls through to its own direct `gh` fetch exactly once, caches it, and a second immediate call on the standby reads that cache (no second `gh` call, no second SSH attempt).
3. **Standby reads the primary's fresh copy without calling GitHub itself**: SSH `cat` returns a fresh stamped payload → `_open_issues` returns its issues with zero `gh` calls, and writes it to the local cache (verified by a follow-up call making zero further SSH/`gh` calls).
4. **Queue order and rework list identical from cache vs. direct read** (bullet 3): build the same issues list two ways — once served from a pre-seeded fresh cache file, once via a forced real fetch — and assert `ticket_queue.build_queue`/`rework_status.collect` (via `_unclaimed_ready_tickets`) produce byte-identical output.
5. **Corrupt/malformed local cache file** (not valid JSON, not a JSON object, missing the `"issues"` key) → treated as missing/stale, falls through to a real read, never raises.
6. **Garbled/oversized/malformed SSH response** (empty string, non-JSON garbage, a huge string) from the primary → treated as an unusable peer copy, falls through to the standby's own direct read, never raises.
7. **Cache directory unwritable** (write raises `OSError`) → the freshly fetched issues are still returned to the caller; the write failure is only logged, never swallows a successful GitHub read.
8. **`ticket_queue._fetch_open` delegates to `ticket_pipeline._open_issues`**: when it returns `None`, `_fetch_open` raises (so `running_tickets`'s existing try/except path — ticket shown by number only — still works); when it succeeds, no independent `gh issue list` subprocess is invoked by `ticket_queue.py` itself (grep/mock assertion that the old direct call site is gone).
9. **Repeats/idempotency**: calling `_open_issues` twice back-to-back within the tolerance window never calls `gh` or `ssh` the second time (covers the "ten callers... still make one read" framing for the simple sequential case too).
10. **Wrong machine / role flips mid-run**: primary's own call, when its local cache is fresh, never attempts the peer-read branch at all (primary should never SSH itself).
11. **Existing behavior preserved**: the current `test_scan_unreadable_queue.py` suite (deferred/retried/broken `gh` calls, `_UNREADABLE` bookkeeping) continues to pass unmodified — the cache sits in front of, not instead of, that retry logic.

Not a unit test — a **manual/operational verification** after merge, same method PRD #1463 used: a 30-minute before/after comparison of `ticket_queue`/`rework_status` call counts in `~/.claude/logs/gh-calls.jsonl` on both Macs, confirming the drop (bullet 4). I'll list this as a task-list step, not a pytest.

No Decisions section — the one real tunable (the 5-minute freshness limit) has a direct precedent in the parent PRD's own stated freshness bar, so I'm treating it as a grounded design choice rather than an open question for Gil.

## Task List

1. Add `OPEN_ISSUES_TOLERANCE_S`, `_open_issues_cache_path(repo)`, and a per-repo lock path constant to `lib/ticket_pipeline.py`.
2. Write the tests in the list above (all should fail against current code) in a new `lib/tests/test_open_issues_cache.py`, plus the `_fetch_open`-delegation tests added to `lib/tests/test_ticket_queue.py`.
3. Add the autouse `_isolate_open_issues_cache` fixture to `lib/tests/conftest.py` (tmp path for the new cache dir), matching `_isolate_board_registry`'s pattern.
4. Implement the cache-aware `_open_issues(repo)` in `lib/ticket_pipeline.py`: local stamped read → lock → re-check → primary direct-fetch-and-cache, or standby peer-read-via-`brief_fallback.read_remote`-and-cache-or-fall-through-to-own-fetch.
5. Update `lib/ticket_queue.py:_fetch_open` to delegate to `ticket_pipeline._open_issues`, removing its own `gh issue list` subprocess call.
6. Run the full existing `test_scan_unreadable_queue.py`, `test_ticket_queue.py`, `test_rework_status.py`, `test_scanner_handover.py` suites to confirm no regression.
7. Run the full Python test suite (merge-gate parity) before raising the PR.
8. Post-merge: run the 30-minute before/after `gh-calls.jsonl` comparison on both Macs and note the before/after counts in the PR evidence.