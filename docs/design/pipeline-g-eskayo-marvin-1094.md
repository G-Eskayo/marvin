## North-star fit

**Reuses before adding anything new:**
- `dashboard/webhook-server/ci_status.js` `ciState()` (merge_order.js:155 already calls it for a PR's own checks) and `gateCheckNames()` (ci_status.js:97) — reused unmodified to classify main's own head-commit checks, scoped to the same required-check names branch protection enforces.
- `dashboard/webhook-server/gh_watch.js`'s existing commit-check-watch infra (`checkRunsEndpoint`, `checksDigest`, `createCheckWatcher`/`startCheckWatch`, already wired in `dashboard/webhook-server/index.js:502-505` for PR heads) — extended to also watch main's own head, so "CI finished on main" is a *trigger* (CONTEXT.md "Triggers over polling", line 879) instead of a poll loop, matching how PR checks are already watched (CONTEXT.md line 893-898).
- `dashboard/webhook-server/merge_order.js` `healthCountsFor()` (merge_order.js:55-59, the exact "only the current commit counts" rule already proven for the local health check) and the `HOLD_UNTIL`/`stillHeld` "later" back-off (merge_order.js:113-140) — reused for the CI-unreachable retry and the silent-CI deadline.
- `lib/machine_profile.py` `machine_label()` — reused for Health's "fails only on `<machine>`" wording, the same function `code_sync.py` and `morning_brief.py` already use.
- `lib/pr_ticket_check.py` `is_red_ticket()` (the Python twin of `merge_order.js`'s `isRedTicket`) — reused by `auto_merge_regression._main_green()` instead of reading the local `main_health.STATE` file.
- `config/launchd/com.marvin.nightly-reset.plist`'s exact "ships, not loaded" convention (an XML comment stating the one-time `cp` + `launchctl bootstrap` install step) — reused verbatim for the new nightly main-health job.
- `lib/ticket_pipeline.py` `_background_checks()` (line 240, already the one call site that starts `main_health.py refresh`) — edited, not replaced with a new trigger mechanism.

**Why this is the simplest sufficient shape:** the actual bug (confirmed by the 2026-12-02 comment and by `dashboard/test/merge_queue_main_state.test.js:16-19`, which currently *asserts* the wrong behavior — "a red check on the current commit does [make main red]") is that `mainStateFrom()` ORs a local, single-machine signal into the same `red` flag GitHub CI's ticket sets. The fix is to stop doing that, not to rebuild the queue. The harder parts of the ticket (CI pending/stale/silent) are new, but every piece of them is an existing pattern pointed at a new commit (main's head) instead of a PR's head — no new polling loop, no new state store.

**Where it spends/saves resources:** removes the full local suite from running on every main move (currently triggered from every hourly `_scan()` via `_background_checks()`) down to one nightly run + on-demand, which is the AC's own "one full suite per main move instead of two" (north star 1). It adds one extra `gh api .../check-runs` read per queue evaluation for the engine repo only, and one extra watched head in the existing 20s/ETag check-watcher (free on a 304) — negligible against the GitHub budget (CONTEXT.md line 1677-1683 shows headroom; this tracks on the order of 1 extra watched head, not a new polling surface).

**Phone-OS direction:** neutral — infrastructure correctness, not reachability or generality. Doesn't help or hurt.

**More capable or more passive:** more capable. Gil stops being paged to manually clear a deadlock the system created for itself (the 2026-12-02 "cleared today by hand" incident) and stops losing merges to a flaky local run that CI already disagreed with.

**Does a north star argue against it?** No — this *is* north star 1's "shed low-priority work and keep flying": the local full suite is low-priority (redundant with CI) and must stop holding the only thing that matters (the merge queue).

## Decisions

<!-- marvin:decisions -->
### ci-silent-deadline: How long should GitHub CI be silent on main's head (no check-runs posted, or stuck pending) before the Mac's own local `main_health` result is used as a stand-in, instead of waiting indefinitely?
- [ ] A: 90 minutes (comfortably past the slowest CI job's own 60-minute timeout; errs toward waiting)
- [ ] B: 45 minutes (closer to a typical full CI run; risks a false "silent" call if CI is just slow that day)
- [ ] C: No deadline — always wait for GitHub CI, never fall back to the local run (simplest, but reproduces the original "main_health ran nightly and GitHub CI once broke for an hour" exposure this ticket is partly meant to close)

### ci-pending-blocks-fix: While CI is still checking main's current head (pending/not yet reported), should a PR that closes the open main-red ticket still be held too, or allowed to jump the queue immediately?
- [ ] A: Held like every other PR until CI reports (Recommended: we don't yet know whether a fix is even needed, so letting a "fix" PR merge onto an unverified head could stack a second change on top of a break nobody's confirmed is real)
- [ ] B: Let a fix-ticket PR go immediately, same as today's "main is red" rule

<!-- /marvin:decisions -->

I'll implement against A/A as the recommended defaults and the PR will carry this block so Gil can change either with one click; nothing here blocks starting the work below.

## Tests first

**From "How we'll try to break it":**
1. Feed the queue a green CI result for main's previous commit while the head is red or pending → `mainStateFrom`/the loader always fetch check-runs keyed to the *current* `headSha` string (never a cached one); test that a `mainCi` object whose own `sha` disagrees with `headSha` is rejected (treated as unknown, not "green"), mirroring `healthCountsFor`'s existing sha-match test.
2. CI reports a cancelled run on the head → never "green". `ci_status.js`'s `ciState()` already buckets `CANCELLED` into `failing` (ci_status.js:6); test that a cancelled check-run on main's head sha yields `mainState.red === true`, never `pending` or green-by-omission.
3. GitHub unreachable (the `gh api .../check-runs` call throws) → the queue waits with a named reason, never merges on an unknown state. Test: `createQueueLoader` with a throwing `exec` for the check-runs call still returns a `mainState` with `red: false` AND `pending: true` (not silently green), and `mergeOrder()`'s reason names it ("can't reach GitHub to check main").
4. The fallback local run itself hangs → it times out once and the queue says so. Test `main_health.py`'s `_refresh_once`/`refresh()`: a `run_suite` that raises `subprocess.TimeoutExpired` is caught and written to `STATE` as `{"ok": False, "summary": "timed out after …"}`, not left crashing with the old stale record still on disk.
5. The local nightly run fails while CI is green → a merge still goes through. Exactly the Dec-2 regression test: `mainStateFrom({ health: {sha: HEAD, ok: false}, headSha: HEAD, mainCi: {state: 'passing'} }).red === false`, and `healthRed === true` is still reported (display only).

**The exact case from the 2026-12-02 comment:**
6. Same sha, CI success, local `ok: false` → `red: false`, `healthRed` reported for display only — the literal test the comment asks for, replacing the now-wrong assertions in `dashboard/test/merge_queue_main_state.test.js:16-19,42-44`.

**Misuse the section didn't name:**
7. Bad/malformed `check-runs` JSON from `gh api` (truncated, non-JSON) → treated as unknown/unreachable, never as red or green (defensive `JSON.parse` wrapped the same way `createQueueLoader` already wraps `gh pr list`).
8. Empty check-runs array (push event hasn't produced any checks yet) → `ciState` already returns `state: 'none'` for an empty rollup; test it's grouped with "pending" (waits, eligible for the deadline fallback), not treated as green.
9. Huge rollup (100+ check-runs across re-runs) → `--paginate` already used elsewhere (`lib/branch_protection.py:51`); test `ciState`/`checksDigest` over a >100-item array still finds a single `FAILURE` among many `SUCCESS`es.
10. Repeats/concurrency: two queue evaluations racing while main moves mid-fetch (headSha read, then check-runs fetched for a sha that's already stale by the time the second call returns) → test that the returned `mainState.headSha` always matches the sha the check-runs were actually fetched for (no mixing an old check result with a new headSha).
11. A person's mistake — a hand-filed `bug`+`priority:p0` ticket titled "Main is red" with no CI involvement at all → must still hold the queue regardless of what the direct CI read says. Extends the existing test "CI's main-red ticket still makes main red, whatever the local check says" to also say "...whatever the direct CI-head-check says" (`mainCi: {state: 'passing'}` + an open hand-filed ticket → `red: true`).
12. Stale state: Health never again claims "Merges are refused until it is fixed" for a local-only failure. Test `check_main_health()`'s red branch is deleted/replaced; a local `ok: false` on the current sha now returns `severity: 'yellow'` naming the machine (`fails only on <machine>`), and a local `ok: true`/stale/missing case is unchanged.
13. Wrong permissions / stale state for the nightly job: the plist ships un-loaded; a test (or a single assertion in an existing config-sanity test, e.g. alongside other `config/launchd/*.plist` checks if one exists) confirms the new plist is valid XML and present in `config/launchd/`, not already symlinked into any committed LaunchAgents list.
14. Each dependency failing: `lib/auto_merge_regression.py`'s `_main_green()` reading `gh` for the open main-red ticket when `gh` itself fails → fails closed (`main_green = False`), same as its current `except (OSError, ValueError, AttributeError): return False`.

## Task List

1. `dashboard/webhook-server/merge_order.js`: stop ORing `healthRed` into `red` in `mainStateFrom()`; add `mainCi` as an input (`{state, failing, pending, sha}` from a direct check-runs read of main's head, or `null`); compute `red = redTickets.length > 0 || mainCi?.state === 'failing'`, `pending = mainCi?.state === 'pending' || mainCi?.state === 'none' || mainCi === 'unreachable'` gated by the deadline fallback, and fold a matching, current-sha local health failure into `red` **only** once the silent-CI deadline has passed. Keep `healthRed` in the return value, display-only.
2. `dashboard/webhook-server/merge_order.js`: extend `HOLD_UNTIL`/`HOLD_TEXT` (or an equivalent small map) with the two new wait reasons ("CI is still checking main", "can't reach GitHub to check main"), and make `mergeOrder()` show them ahead of the existing "main is red" reason for every PR while `main.pending` is true.
3. `dashboard/webhook-server/merge_facts.js`: in `createQueueLoader`, alongside the existing `headSha` fetch (line 136-140), fetch `gh api repos/{repo}/commits/{headSha}/check-runs --paginate` for the engine repo, map the REST shape into `ciState()`'s rollup shape (same mapping `gh_watch.js:129` already does), filter to `gateCheckNames()`, and pass the resulting `mainCi` (plus a `checksDigest()` string for step 7) into `mainStateFrom`. A throw from this call becomes `mainCi: null`/"unreachable", never a guess.
4. `dashboard/webhook-server/ci_status.js`: no behavior change expected; confirm (with a test) that `ciState()` and `gateCheckNames()` work unmodified against the REST-mapped rollup for a commit, not just a PR's GraphQL rollup.
5. `dashboard/webhook-server/index.js`: add main's current head (from the merge queue's last-evaluated `view.main`) to the heads list passed into the existing `startCheckWatch({getHeads: queuedPendingHeads, ...})`, so a change in main's own CI state pings `mergeQueue.kick(repo)` promptly instead of waiting for an unrelated trigger.
6. `lib/health_checks.py`: rewrite `check_main_health()`'s red branch so a local failure is always `yellow`, worded "fails only on `<machine>`" (via `machine_profile.machine_label()`, reading a new `machine` field from the state file), and never says merges are refused. Update the function's docstring to match.
7. `lib/main_health.py`: record `machine_profile.machine_label()` in the written state (`_write`/`refresh`); wrap the `run_suite()` call in `_refresh_once` so a `subprocess.TimeoutExpired` (or any run crash) is caught and written as a timed-out verdict instead of propagating uncaught.
8. `lib/ticket_pipeline.py`: remove the `_refresh_main_health()` call from `_background_checks()` (line 240-241), so the full suite no longer runs on every hourly scan/main move. Leave `main_health.py refresh` itself callable on demand (unchanged CLI).
9. Add `config/launchd/com.marvin.main-health-nightly.plist`, copying `com.marvin.nightly-reset.plist`'s exact shape and its "ships, not loaded — install with `cp` + `launchctl bootstrap`" comment convention, scheduled to avoid the nightly-reset window (e.g. 3:30 AM).
10. `lib/auto_merge_regression.py`: replace `_main_green()`'s read of `main_health.STATE` with a check of the open main-red ticket (reusing `lib/pr_ticket_check.py`'s `is_red_ticket()` over `gh issue list --label main-red --state open`, failing closed on any `gh` error exactly as today).
11. Amend `docs/adr/0064-auto-merge-low-risk-prs.md`, `docs/adr/0061-check-after-merge-retest-only-on-overlap.md`, and `docs/adr/0078-test-exactly-what-lands.md`: each gets a dated (2026-12-02) amendment paragraph correcting the "main-health is the backstop / refuses merges while main is red" language to "GitHub CI's direct check-run read of main's head is the backstop; `main_health` is local, nightly/on-demand, and display-only."
12. `CONTEXT.md`: add a dated entry under the merge-queue section recording "GitHub CI is the one judge of main (2026-12-02, marvin#1094)", pointing at the amended ADRs.
13. Update the stale "after-merge full suite" line in `lib/test_slot.py`'s module docstring (line 8) to describe the nightly/on-demand trigger instead.
14. Write/update tests 1-14 above (`dashboard/test/merge_queue_main_state.test.js`, `dashboard/test/merge_order.test.js`, a new or extended `dashboard/test/merge_facts.test.js`, `lib/tests/test_health_checks.py`, `lib/tests/test_main_health.py`, `lib/tests/test_ticket_pipeline.py`, `lib/tests/test_auto_merge_regression.py`) before making the matching code changes, red-green.
15. File two new GitHub issues, each labelled to match this one and body `Part of #1094`: slice 2 ("hermetic tests by default: `lib/tests/conftest.py` denies gh/pgrep/ps/lsof/xcrun/simctl/xcodebuild/ssh and real `~/.claude`/`~/.cache` writes unless `@pytest.mark.real_machine(\"why\")`") and slice 3 ("repo-wide rule checks always run on every PR, whatever changed, with a test proving the selector honours the full list").
16. Run the full Python + dashboard suites locally before opening the PR (per "Full suites before a hand-merge" / main-green-one-judge discipline), and open the PR with the Decisions block above verbatim.