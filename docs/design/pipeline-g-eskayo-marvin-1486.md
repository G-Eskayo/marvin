## North-star fit

Reuses, before adding anything new:
- `box_build.py`'s own `_read_json`/`_write_json`/`_append_log` (`lib/box_build.py:84-104`) for the new settle-retry queue — same atomic-write/best-effort-log helpers, no new I/O primitive.
- `box_build.box_vm()`'s single-slot `fcntl.flock(..., LOCK_EX|LOCK_NB)` pattern (`lib/box_build.py:626-630`) for per-entry settle-retry locking — same mechanism that already keeps two VM builds from racing for one slot, applied to one settle queue entry instead.
- `cleanup_sweep.find_stale_claims`/`sweep_stale_claims`'s dependency-injection shape (`lib/cleanup_sweep.py:441-475`) — extended with one more injectable reader, not replaced.
- `ticket_pipeline.py`'s existing side-step pattern `_owner_decisions`/`_parked` (`lib/ticket_pipeline.py:243-261`, wired at `:1016-1019`) — the new settle-retry step is a sibling of these, same "never breaks the scan" try/except shape.
- `device_status.py`'s existing `tickets` field (`lib/device_status.py:33-43,56-72`), already rendered generically by `dashboard/src/components/DeviceColumns.jsx:68-76` regardless of the device's busy/idle/unreachable state. **No frontend change is needed at all** — confirmed by reading `dashboard/test/devices.test.jsx:82-90`, which renders `d.tickets` unconditionally. The fix is entirely in the Python row-builder.
- `running_tickets.py`'s existing `box_build.running()` call (`lib/running_tickets.py:70-75`) — same reader, reused for the dashboard row instead of a new one.

Why this is the simplest sufficient approach: three small, local additions (a queue file next to the existing per-run record file; one more branch in an existing age check; one more field merged into an existing row-builder), each following a pattern already proven in this file. No new daemon, no new schedule, no polling — the retry rides the existing hourly scan and the existing daily sweep.

Where it spends/saves: pure local file reads/writes (no new network calls); the dashboard fix reuses an existing render path, so zero new UI code. Token cost is near zero (plan + a few hundred lines of code/tests, no new services).

More capable, not more passive: this removes a manual-release chore from Gil (ticket 961 needed a by-hand unstick) and fixes a dashboard that was lying about what mac-mini-2012 was doing, which is a prerequisite for trusting the dashboard at all — a correctness fix, not new automation that takes a judgment call away from him.

The ticket's own "Purpose" section matches the code as I read it: `box_build.run()` (`lib/box_build.py:431-434`) does catch the settle exception into `settled["settle_error"]` but never logs it into `box-builds.jsonl`'s `entry` dict and never queues a retry — confirmed, no correction needed.

## Tests first (one per break-it case, plus the misuse cases the ticket's list didn't spell out)

**lib/tests/test_box_build.py** (settle queue + retry):
1. A settle exception is logged into `box-builds.jsonl`'s entry (`settle_error` present) **and** queued (a queue file exists with repo/number/outcome/findings/run_id/claim_label).
2. `retry_pending_settles()` with a working `settle` resolves the queued entry, removes the queue file, returns it in the resolved list, and logs a `settled_on_retry` entry — "the settle waits and succeeds after, exactly once" (call `settle` and assert call count == 1).
3. `retry_pending_settles()` with a `settle` that still raises leaves the entry queued (rewritten with the new error and incremented `attempts`), returns nothing resolved, and a second retry call still finds it.
4. **Two scans retrying the same settle at once**: hold the queue file's flock open (simulating a concurrent retry already in progress) before calling `retry_pending_settles()`; assert `settle` is never called and the file is untouched.
5. A malformed/truncated queue file (bad JSON, missing `repo`/`number`) is skipped without crashing `retry_pending_settles()` and never counts as "active" (see test 9).
6. Queuing itself never breaks `run()`: if the queue directory can't be written (e.g. a file sits where the directory should be), `run()` still returns a `settle_error` result instead of raising.
7. `box_build.active_tickets()` returns the union of a live VM-build record and a pending-settle entry for distinct tickets, and is empty when neither exists.
8. `box_build.active_tickets()` ignores a dead/unreadable record (reuses `running()`'s own pid-liveness cleanup — no new behavior to test beyond confirming the union still works).

**lib/tests/test_cleanup_sweep.py** (box-specific stale-claim release):
9. A `claimed:mac-mini-2012` issue with no running box record and no pending settle (`box_active` returns `set()`) is released **regardless of its age** (e.g. 1h old, well under the normal 24h threshold) — the acceptance criterion itself.
10. A `claimed:mac-mini-2012` issue claimed in the last `BOX_CLAIM_GRACE_HOURS` (a few minutes) is **not** released even with no record yet — the race between claim and `box_build.run()` writing its record (misuse case the ticket's list didn't spell out: "wrong order").
11. A `claimed:mac-mini-2012` issue whose `(repo, number)` is in `box_active()` via a running record is not released even when very old (a long build is progress, not a stale claim).
12. Same, via a pending settle entry instead of a running record.
13. Non-box `claimed:*` issues are unaffected (still pure age-based) — regression guard mixing a box and a non-box claim in the same scan.

**lib/tests/test_device_status.py** (dashboard box usage):
14. `device_statuses()` merges box VM-build tickets (`ticket`, `elapsed`-capable `started_at`) into the box device's row `tickets`, alongside the box's own host-job tickets if any — "next to host jobs."
15. The merge happens even when the box reads as `busy` with a host job (e.g. a health check) — "a building box reads as only health running" must stop being true.
16. The merge happens even when the box is `unreachable` in Tailscale (VM-build tracking is local to the dispatching Mac, independent of the box's own reachability) — misuse case the ticket's list didn't spell out ("each dependency failing": Tailscale/ssh down mid-build).
17. No box ticket in flight → no `tickets` key added for the box (matches the existing `if tickets:` convention, no empty-array noise).
18. The box-tickets reader raising (e.g. `box_build` unreadable) never crashes `device_statuses()` — degrades to no tickets shown, not an error.

## Decisions
<!-- marvin:decisions -->
### retry-cap: Should a settle that keeps failing past N attempts get surfaced to you instead of retrying forever?
- [ ] A: Retry forever, silently, like it does today for other backoff paths (simplest; a chronic failure already shows up as a stuck `claimed:mac-mini-2012` label a person would eventually notice)
- [ ] B: After a cap (e.g. 10 attempts / 48h), stop retrying and post a comment on the ticket + leave it queued for manual inspection (mirrors `run_ticket.settle`'s own `MAX_CONSECUTIVE_RETRIES` parking pattern)
- [ ] C: After the same cap, release the claim outright (fall through to a normal failed-build comment) so the ticket re-enters the queue instead of sitting parked

## Task List

1. `lib/box_build.py`: add `SETTLE_QUEUE_DIR` constant; add `_queue_settle()` (best-effort, never raises); call it from `run()`'s existing settle-exception branch, and add `settle_error` to the `entry` dict before `_append_log(entry)`.
2. `lib/box_build.py`: add `pending_settles()` (reads/validates queue dir) and `active_tickets()` (union of `running()` + `pending_settles()`, keyed by `(repo, ticket)`).
3. `lib/box_build.py`: add `retry_pending_settles()` — per-entry `flock`, calls `settle`, removes the file and logs on success, rewrites with the new error/attempt count on failure, skips a locked entry; never raises.
4. `lib/tests/test_box_build.py`: extend the `isolated` fixture to monkeypatch `SETTLE_QUEUE_DIR` alongside the existing paths; add tests 1-8 above.
5. `lib/cleanup_sweep.py`: add `BOX_CLAIM_GRACE_HOURS` constant; extend `find_stale_claims()` with an injectable `box_active` parameter and the box-specific branch (grace window, then bypass the normal threshold when not in `box_active()`); thread `box_active` through `sweep_stale_claims()`.
6. `lib/tests/test_cleanup_sweep.py`: add tests 9-13 above.
7. `lib/ticket_pipeline.py`: add `_retry_box_settles()` (same try/except shape as `_owner_decisions`/`_parked`), call `box_build.retry_pending_settles()`; wire it into `_scan()`'s `if not dry_run:` side-step block next to "Owner decisions"/"Parked choices".
8. `lib/device_status.py`: add `_default_box_tickets()` (lazy `import box_build`, maps `running()` records to `{id, label, started_at}`); after building `out` in `device_statuses()`, merge the box device's row with these tickets (append, don't replace, any existing host-job tickets); accept an injectable `box_tickets` param for tests.
9. `lib/tests/test_device_status.py`: add tests 14-18 above.
10. Run the full Python suite (`lib/tests/test_box_build.py`, `test_cleanup_sweep.py`, `test_device_status.py`, `test_ticket_pipeline.py`, `test_running_tickets.py`) plus the dashboard JS suite, to confirm no regression per `feedback-full-suites-before-hand-merge`.
11. Apply the owner's answer to the `retry-cap` decision once given; if B or C, add the escalation path to `retry_pending_settles()` and its tests before merging.
## Amended by the interactive finish (2026-12-02)

The pipeline's last round was parked on review findings; the build was finished by hand and the design changed where
the findings showed it was wrong:

- **One retry lock for the whole pass, held across every `settle()` call** (`SETTLE_LOCK_NAME` in the queue folder,
  never unlinked, `LOCK_NB`). A second overlapping pass gets `locked` and settles nothing. The per-entry lock files
  (and their unlink-after-success race) are gone.
- **Entries are removed by identity.** One file per run, named by its run id; a pass only ever unlinks the file it
  settled, so an outcome `run()` queues for the same ticket mid-pass survives to the next pass. Within one pass the
  newest entry per `(repo, ticket)` is settled and older ones are dropped as `superseded`.
- **Readers are lockless and never read "couldn't look" as "empty".** `pending_settles`/`active_tickets` raise
  `SettleQueueUnreadable` when the queue can't be listed; `running_tickets.box_running` then marks the box unreadable,
  so `_live_runs` returns None and the scan's dead-claim rule doesn't release on a guess.
- **The stale-claim release is the scan's existing dead-claim rule, not a new box branch in `cleanup_sweep`.**
  `box_running` now counts queued settles as running, so a box claim with no live build and no queued settle is
  released by `ticket_agents.plan_stale_claims` (6h idle), and one with a queued settle is not. Tests 9-13 above moved
  to `test_ticket_pipeline.py`/`test_running_tickets.py` accordingly.
