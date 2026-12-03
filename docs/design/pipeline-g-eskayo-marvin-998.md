## North-star fit

**Reuses before adding anything new:**
- `lib/code_sync.py:pull()` (already exists and works — the "Fix first" finding that it's missing is stale; it's a real top-level function with its own flock (`_run_lock`), conflict handling, and logging). `webhook_restart.py:main()` will call it directly instead of shelling out.
- `lib/dashboard_rebuild.py:decide()`/`_facts()` — the exact same "pure decide, impure facts, settle + backoff" shape `webhook_restart.py` already follows for a sibling problem (#443/#1106). No new architecture needed, just extend the existing one.
- `dashboard/webhook-server/rebuild_check.js:createRebuildCheckTrigger()` — the exact throttled-spawn pattern for "a change watch wakes a decide script." Clone it as `webhook_restart_check.js` rather than inventing a new trigger shape.
- `dashboard/webhook-server/index.js`'s `gh_watch.ping` callback (where `rebuildCheck(repo)` already fires on every G-Eskayo/marvin change) — wire the new trigger in beside it instead of adding a second change-watch.
- `dashboard/webhook-server/merge.js:withMergeMark()`'s existing `finally { ...; kick() }` (marvin#940: "a merge ending is a trigger") — add the new trigger call there for "a merge in flight makes it wait, then runs when the merge ends," instead of building a new wait-loop.
- `dashboard/webhook-server/merge_progress.js:inflightPath()` (`~/.claude/logs/merge-inflight.json`) — read directly; no new in-flight signal needed.
- `lib/health_checks.py:_run_errors_remote` / `_run_repo_state` (SSH-or-local, raise-on-failure-so-doubt-isn't-green) and `merge_machines()`/`merge_service_result()` — the existing cross-machine check shape for the new Health row.
- `lib/health_checks.py:check_sync_stuck` already turns Health amber/red with a reason when a pull fails/conflicts — I am **not** duplicating "pull failed, say why"; the new check only needs to add "pull succeeded but the process hasn't restarted yet."

**Why this is the simplest sufficient approach:** every piece of this ticket already has a near-identical solved instance in the codebase (#443 solved "merge → instant check → decide → act" for the dashboard app; #1106/#1264 solved "don't restart mid-merge, resume after"). The work is composing those same shapes for the webhook server's own restart, not designing something new.

**Where it spends/saves:** one more `git fetch`/`pull` per instant trigger (throttled to ≥1/60s per trigger source, already idempotent and cheap when nothing changed) and one more tiny HTTP-free local check inside Health's existing cross-machine sweep. No new daemons, no new HTTP endpoints, no JS changes to the merge path's hot logic beyond two one-line trigger calls.

**Phone-OS direction:** indirect — keeps the merge gate (the thing that lets MARVIN build itself) actually running the code it was just told to run, which every other automation depends on.

**More capable or more passive:** more capable — removes a silent 3-day-stale-server failure mode nobody would otherwise notice; Health now says so instead of requiring Gil to find it by hand again.

**Ticket's own stated fit:** none stated in the ticket body (it only has "What to build" / AC / break-list / fix-first) — nothing to check against.

**Machine:** `lib/` runs wherever cron/webhook fires it — on the Mac mini (the "claimed:mac-mini" label), matching the project's "any pull-only/merge Mac can run this" convention already in `code_sync.py`/`merge_machines()`.

## Tests to write first

**Python — `lib/tests/test_webhook_restart.py` (extend; delete nothing, the current file is correct and has no duplicate):**
1. `decide()` skips with a clear reason when `merge_inflight=True`, even if otherwise due for a restart.
2. `decide()` restarts once `merge_inflight=False` again, with everything else unchanged (merge ending un-blocks it immediately, not after `BACKOFF_SECONDS`).
3. A skip for `merge_inflight` never looks like "backing off" in its reason text (so Health/logs show the real cause).
4. `_facts()` reads `merge-inflight.json`: missing file → not in flight.
5. `_facts()`: `{}` (empty object, the real "idle" shape per `merge_progress.js`) → not in flight.
6. `_facts()`: non-empty object (one PR url entry) → in flight.
7. `_facts()`: malformed JSON, a JSON array instead of object, 0 bytes, huge garbage file → fails open to "not in flight" (doubt must not be the thing that blocks a restart forever, matching the project's existing fail-open convention for this same file in `merge_progress.js`).
8. `main()` calls `code_sync.pull()` on `~/.agents` before computing facts.
9. **Regression test for the exact root cause that parked this ticket twice**: `code_sync.pull` raising (any `Exception`) must not prevent `decide()`/the restart path from running — assert `main()` still reaches and acts on a `decide()` that says "restart" even when the pull call throws.
10. A pull that fails/conflicts (simulate via a fake `code_sync.pull` that leaves facts unchanged) → `decide()` naturally says "skip: server is current" (old server correctly keeps running; nothing special-cased).
11. Two near-simultaneous `main()` invocations (two threads/processes) → only one reaches `launchctl kickstart` (a new non-blocking lock around the decide+restart section; the second exits quietly, logging why).
12. A bad/garbage value for `last_attempt_ts`'s file, or an unreadable `ATTEMPT_FILE`, doesn't crash (`_mtime`'s existing try/except already covers this — add a test asserting it, since it's untested today).
13. Wrong permissions on `ATTEMPT_FILE`'s directory (can't write) → `main()` doesn't crash; restart attempt is still logged even if the attempt-file write fails. *(only add this if `_mtime`/write path doesn't already fail closed safely — verify during implementation; keep or drop based on what's actually reachable.)*

**Python — `lib/tests/test_health_merge_service.py` (extend) or a new `test_health_merge_server_version.py`:**
14. Green when the remote/local fact-gatherer reports the running server's code is current against `origin/main`.
15. Amber when it reports the server is behind, with a reason naming how far behind.
16. The merge machine is unreachable/offline → "can't verify" (yellow), never a false green and never counted as "behind."
17. The fact-gatherer returns malformed/non-JSON output (SSH hiccup, truncated output) → doubt, not amber, not green.
18. Works identically for the "here" (local) case and the remote (SSH) case — same severity logic, different transport.

**JS — `dashboard/test/webhook_restart_check.test.js` (new, mirrors `rebuild_check.test.js`):**
19. A fired trigger spawns the venv python on `lib/webhook_restart.py`, detached, `stdio: 'ignore'`.
20. A burst of triggers within `minGapMs` → one spawn; after the quiet period, a new trigger spawns again.
21. `spawn` throwing (ENOENT, missing python) is swallowed — the watch must keep running.

**JS — `dashboard/test/merge_memory_guard.test.js` or a new test (extend `withMergeMark` coverage):**
22. `withMergeMark`'s `finally` also fires the webhook-restart-check trigger (alongside the existing `kickMemoryGuard` call) exactly once per merge, on success, on failure, and on a throw from `merge()`.
23. A webhook-restart-check trigger that throws (bad spawn) doesn't break the merge result being returned (mirrors test 21's spawn-error coverage, but asserting `withMergeMark`'s own return value/throw-passthrough is unaffected).

**Misuse cases the ticket's break-list didn't spell out, added per the repo's adversarial-TDD rule:**
24. `merge-inflight.json` owned by another uid / unreadable permissions → fails open to "not in flight" (doubt), same as malformed JSON (test 7's sibling).
25. Stale `ATTEMPT_FILE` with a clock-skewed (future) timestamp doesn't produce a negative/absurd backoff that either never restarts or restarts instantly — bound the comparison the same way `decide()` already does with `now - last_attempt_ts`; add a test with `last_attempt_ts > now`.

## Decisions

None. Every open question above (where to read "merge in flight" from, which existing trigger points to extend, how Health sources the running version) has one reasonably-clear best answer given what's already in the codebase, and the ticket's own "What to build"/"Fix first" sections are concrete enough that nothing here is a genuine design fork for the owner to pick between.

## Task List

1. **`lib/webhook_restart.py`**: add `merge_inflight: bool` to `decide()`'s signature with a new skip branch ("a merge is in flight; waiting for it to end"), ordered before the backoff check.
2. **`lib/webhook_restart.py`**: add `_merge_inflight() -> bool`, reading `~/.claude/logs/merge-inflight.json` (reuse the exact path `merge_progress.js:inflightPath()` writes), fail-open to `False` on any read/parse/shape error; wire it into `_facts()`.
3. **`lib/webhook_restart.py`**: in `main()`, call `code_sync.pull(HOME / ".agents")` first, wrapped in its own narrow `try/except Exception` that logs and falls through — `decide()` must always run afterward regardless of pull's outcome (this is the exact bug that parked the ticket twice; the test in step 9's list must pass).
4. **`lib/webhook_restart.py`**: add a short, non-blocking `fcntl.flock` guard (new lock file, e.g. `~/.claude/logs/webhook-restart.lock`) around the pull+decide+restart critical section in `main()`; a second concurrent run logs "skipped — another check is already running" and exits cleanly.
5. **`lib/webhook_restart.py`**: add a fact-gathering mode for Health (e.g. `--status-json`: `git fetch origin main`, compute the same `server_start_ts`/`webhook_commit_ts` facts against `origin/main`, print JSON to stdout) without changing the normal cron/trigger path's behavior.
6. **`lib/tests/test_webhook_restart.py`**: add tests 1–13 from above.
7. **`dashboard/webhook-server/webhook_restart_check.js`** (new): clone `rebuild_check.js`'s `createRebuildCheckTrigger` shape as `createWebhookRestartCheckTrigger()` (no repo filter — webhook_restart.py always targets `~/.agents`), spawning the venv python on `lib/webhook_restart.py`, detached, throttled by `minGapMs`.
8. **`dashboard/test/webhook_restart_check.test.js`** (new): tests 19–21.
9. **`dashboard/webhook-server/index.js`**: import `createWebhookRestartCheckTrigger`, construct one module-level instance alongside the existing `rebuildCheck`, and call it in the `gh_watch` `ping` callback next to `rebuildCheck(repo)`.
10. **`dashboard/webhook-server/merge.js`**: import `createWebhookRestartCheckTrigger`, construct a module-level instance, and call it inside `withMergeMark`'s `finally` alongside the existing `kick()` call (default-parameterized the same way `kick` is, so it stays test-injectable).
11. **`dashboard/test/merge_memory_guard.test.js`**: add tests 22–23.
12. **`lib/health_checks.py`**: add `_run_webhook_version(target: str | None) -> dict` (bash/ssh "here or remote" runner calling `~/.agents/venv/bin/python ~/.agents/lib/webhook_restart.py --status-json`, raising on failure — same shape as `_run_errors_remote`).
13. **`lib/health_checks.py`**: add `merge_server_version_result(machines, runner=_run_webhook_version)` (pure, testable like `merge_service_result`) and `check_merge_server_version()` wiring it to `merge_machines()`; register it in `default_checks()` near `"merge:service"`.
14. **`lib/tests/test_health_merge_server_version.py`** (new) or extend `test_health_merge_service.py`: tests 14–18.
15. Run the full Python + dashboard suites locally before opening the PR (per this repo's "full suites before a hand-merge" rule), and confirm no conflict with PR #1264's resume-on-restart behavior (a restart while genuinely in flight should no longer happen at all now, making the resume path a pure safety net rather than the common case).