## North-star fit

**Reuses, nothing new where an existing piece already does the job:**
- `lib/code_sync.py:pull()` (real function, confirmed at `lib/code_sync.py:1274`) — the "Fix first" finding said this doesn't exist; it does, and has for a while. The prior failed attempt called it wrong. I call the real signature.
- `lib/dashboard_rebuild.py` (`decide`/`_facts`/`main` shape, `SETTLE_SECONDS`/backoff, job_events) and its JS sibling `dashboard/webhook-server/rebuild_check.js` (`createRebuildCheckTrigger`, wired at `index.js:544` inside `startChangeWatch`'s `ping`) are the exact precedent for "a GitHub change triggers an instant local action, never a poll." I mirror both, for `lib/webhook_restart.py` and a new sibling JS trigger.
- `dashboard/webhook-server/merge_progress.js` (`inflightPath()`, `~/.claude/logs/merge-inflight.json`, `{}` when idle) is the one existing source of truth for "merge in flight" (docs: `dashboard/webhook-server/README.md:29`, ADR-0081 draft: `docs/design/763-macs-look-after-each-other.md:128`). I read that file directly from Python — nobody has a Python reader yet, and CONTEXT.md's "Triggers over polling" rule explicitly wants state read "at the place it's stored," not via a new poll of `/merge-queue` (which is also the thing PR #1264's review flagged as flaky: timeout fail-open, unawaited races).
- `lib/health_checks.py`'s existing `webhook:build` card already sources `webhook_commit_ts` from `origin/main` (`_MACHINE_STATE_SCRIPT` line ~1083) — the "against main" data path is already correct; only its severity grace (2h) needs tightening for this one card.
- `lib/code_sync.py:_run_lock`'s flock idiom, mirrored (not imported — it's repo-keyed and private) as a small dedicated lock for the restart decision, now that a second trigger path makes concurrent runs newly possible.

**Simplest sufficient approach:** one script (`webhook_restart.py`) now does pull → decide → restart, so both call sites (30-min cron, instant GitHub-change trigger) are one code path. No new daemon, no HTTP polling, no new merge-in-flight writer (the Node side already writes it).

**Token/time cost:** the 30-min cron already runs `pull ~/.agents` immediately before `webhook_restart.py` (`lib/launchd/com.marvin.code-sync-push.plist:29`), so my added `code_sync.pull()` call inside `webhook_restart.py` is a harmless no-op "already up to date" there; it's load-bearing only for the new instant trigger, where no prior pull happens. Accepting that one redundant check in the cron path is cheaper than threading a "skip pull" flag through two callers.

**Phone-OS direction:** none directly — this is reliability plumbing for the merge gate, which every other automated change depends on.

**More capable or more passive:** more capable — the owner stops being the one who notices a stale merge server and runs `launchctl kickstart` by hand (ticket's "Found 2026-10-02" story).

No Decisions section: every open point (severity grace removal, fail-closed default on an unreadable inflight file, which Mac is "the merge Mac") is settled by the ticket's own wording or the existing accepted patterns above, not a judgment call that needs the owner's button.

## Tests first

`lib/tests/test_webhook_restart.py` (extend; add `merge_in_flight=False` default to the `d()` helper):
1. `decide()` restarts normally when no merge is in flight (existing cases, unchanged).
2. **Merge in flight** → `decide()` returns `"wait"`, not `"restart"`, when a restart would otherwise happen.
3. Merge in flight but server already current → still `"skip"` (nothing pending; "wait" only when a restart is actually being held back).
4. Merge in flight but still backing off / still settling → still `"skip"` for that reason (merge-in-flight doesn't override those).
5. `_merge_in_flight()` reads the real `merge-inflight.json` shape (`{"<pr_url>": {"id","seq","stage","startedAt","machine"}}`) — non-empty → `True`, `{}` → `False`, missing file → `False`.
6. **Malformed/unreadable** `merge-inflight.json` (invalid JSON; unreadable permissions) → fails **closed** (`True`, don't restart) — the opposite default from most of this codebase's "doubt reads as fine," justified because cutting off a live merge is the worse failure here.
7. **Two triggers racing**: `_lock()` taken twice in-process (nested) — second attempt gets `held=False`.
8. `main()` calls `code_sync.pull(code_sync.DEFAULT_REPO, ...)` for real (not a stub standing in for a nonexistent attribute) before computing facts — the regression test for the exact "Fix first" bug class.
9. **A pull that fails** (`code_sync.pull` raises) → `main()` does not crash; it still reaches `decide()`/judges against whatever is on disk (old server keeps running, no restart of identical code).
10. `action == "wait"` → `main()` writes nothing to `ATTEMPT_FILE` and never calls `launchctl kickstart`.
11. Existing coverage retained: settle, backoff, not-running, no-commit-to-compare, reason text always present, path filter (`dashboard/electron/preload`/`dashboard/src` excluded).
12. Final check (the "Fix first" regression class, not a unit test but a plan step): grep the extended test file for duplicate `def test_` names before finishing.

`dashboard/test/webhook_restart_check.test.js` (new, mirrors `rebuild_check.test.js` 1:1):
1. A change on `G-Eskayo/marvin` spawns `lib/webhook_restart.py` detached, unref'd.
2. Other repos (clarity-captions, marvin-mobile, empty/undefined) never trigger it.
3. A burst of pings within `minGapMs` starts one check; after the quiet period, another.
4. A spawn error (ENOENT) is swallowed — the watch keeps running.
5. Args point at the venv python + `lib/webhook_restart.py`.

`lib/tests/test_health_checks.py` (extend; existing `webhook:build` tests untouched, they still hold):
1. **New, regression-sensitive**: server 30 minutes behind main → **yellow**, where today's code would say green (proves the grace period is actually gone for this card, not just in prose).
2. Still red only at/above `SYNC_RED_AFTER_HOURS` (unchanged threshold, existing test already covers this and keeps passing).
3. `parse_machine_state` turns a non-empty `merge_inflight` raw field into `merge_in_flight: True`; `{}`/empty/malformed → `False` (reporting context: doubt reads as "don't claim it's in flight," the opposite default from the acting path, and that asymmetry gets a one-line comment).
4. Detail text for `webhook:build` mentions the merge-in-flight reason when `merge_in_flight` is true, so "the old server keeps running and Health says why" is answered in the one card, not inferred.

Misuse not explicitly in the ticket's list, covered above: malformed/huge merge-inflight.json (closed-fail test 6), concurrent triggers (test 7), a dependency (`code_sync.pull`) failing (test 9), stale state (`ATTEMPT_FILE`/lock left over — covered by existing backoff tests plus the new lock test).

## Task List

1. `lib/webhook_restart.py`: add `_merge_in_flight()` reading `~/.claude/logs/merge-inflight.json` (fail-closed on doubt); add `merge_in_flight` param to `decide()` with the `"wait"` action, ordered after backoff/settle, before the restart branches; add a small non-blocking `_lock()` (flock, mirrors `code_sync._run_lock`'s idiom) around the decide+act critical section; have `main()` take the lock, call `code_sync.pull(code_sync.DEFAULT_REPO, now)` (catching and logging any exception without aborting), then `_facts()`/`decide()` as before, skipping the lock/lock-held and `"wait"` cases without touching `ATTEMPT_FILE`.
2. `lib/tests/test_webhook_restart.py`: write tests 1–12 above (red first), then make them pass.
3. `dashboard/webhook-server/webhook_restart_check.js` (new): `createWebhookRestartTrigger`, mirroring `rebuild_check.js`, pointed at `lib/webhook_restart.py`, filtered to `G-Eskayo/marvin`.
4. `dashboard/test/webhook_restart_check.test.js` (new): the 5 tests above.
5. `dashboard/webhook-server/index.js`: import and instantiate `createWebhookRestartTrigger`, call it alongside `rebuildCheck(repo)` inside `startChangeWatch`'s `ping`.
6. `lib/health_checks.py`: add a `merge_inflight=` line to `_MACHINE_STATE_SCRIPT` (cat the file, strip newlines); parse it into `merge_in_flight: bool` in `parse_machine_state`; in `evaluate_machine_state`'s `webhook:build` block, drop the `SYNC_YELLOW_AFTER_HOURS` grace (any amount behind main → yellow; red threshold unchanged) and append the merge-in-flight reason to the detail text when set.
7. `lib/tests/test_health_checks.py`: write tests 1–4 above (red first), then make them pass.
8. `dashboard/webhook-server/README.md`: one-line mention of the instant restart-check trigger and what Health now shows (doc hygiene, not test-gated).
9. Run `pytest lib/tests/test_webhook_restart.py lib/tests/test_health_checks.py` and the dashboard vitest suite (`webhook_restart_check.test.js`, existing `health_checks`/`merge_progress` suites) locally before calling this done.