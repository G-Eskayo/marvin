## North-star fit

**Reuses before adding anything new:**
- `lib/main_red.py`'s existing `report()`/`Kind`/`_gh`/`_ensure_label`/ticket-search pattern (file&function) — extended, not replaced, for both the deferred-ticket and flaky-ticket paths.
- `dashboard/webhook-server/merge_facts.js::createQueueLoader` + `fetchMainCiStatus` and `merge_order.js::mainStateFrom`/`HOLD_TEXT` (the exact #1094 infra that already reads main's head CI status live and already has a generalized "silent CI" grace-deadline shape) — extended with one more fact (`mainRerun`), not forked.
- `dashboard/webhook-server/gh_watch.js`'s already-wired main-head check-watch (`index.js:513-516`, added by #1094) as the trigger — "CI finished/changed on main" already pings the queue every ~20s on a free-304 basis; CONTEXT.md's "Triggers over polling" (line 880) already treats that as a trigger, not a poll loop, and real incoming GitHub webhooks are already rejected architecturally (gh_watch.js's own comment: no public URL except Marlin's ngrok domain) — so this ticket's "the webhook" is satisfied by the existing mechanism, not a new listener.
- `dashboard/webhook-server/failure_log.js::recordFlaky`'s exact JSONL contract (the #967 store) — mirrored by a new Python writer with the same shape, rather than inventing a second store.
- `lib/ticket_pipeline.py::_background_checks()` — currently a bare `pass` (left empty by #1094's removal of the local main-health call) — reused as the deadline-fallback's hook, in the exact fail-soft/one-line-summary shape as its siblings `_owner_decisions()`/`_parked()`/`_retry_box_settles()`.
- `merge_order.js::healthCountsFor`'s "only the current commit counts" rule — reused (mirrored in Python) so the deadline fallback never fires on a superseded commit.

**Why this is the simplest sufficient shape, and the landmine it avoids:** both prior attempts on this ticket failed pushing a change to `.github/workflows/ci.yml` ("refusing to allow an OAuth App to create or update workflow `ci.yml` without `workflow` scope" — the automated pipeline's `gh`/git push credential has never had that scope; CONTEXT.md line 1668 shows it was only fixed once, by hand, for a *different* account). Any new permission (`actions: write`, needed to call `gh run rerun`) or new `on: workflow_run` listener would require exactly that edit. This plan touches **zero files under `.github/workflows/`**: `GITHUB_RUN_ATTEMPT` is a GitHub Actions default env var, already present in every step without being declared in the workflow, so `lib/main_red.py` can read it unchanged; and `gh run rerun --failed` is requested from *outside* the Actions run, by our own already-provisioned pipeline `gh` token (the one `main_red.py`'s `_gh`/merge_facts.js's `exec('gh', ...)` already use for issues/PRs), which is a different, unrestricted credential from the git-push OAuth token that was the actual blocker.

**Where it spends/saves:** one extra `gh api .../actions/runs` read per queue tick only while `mainCi === 'failing'` (negligible against the GitHub budget headroom #1094 already measured); it *saves* the token-exhaustion/CI-minutes cost of opening, triaging and dispatching a ticket (and blocking every PR) for a flake that a single free re-run would have cleared — the exact 2026-12-09 incident (#1652) the ticket cites.

**Phone-OS direction:** neutral.

**More capable or more passive:** more capable — Gil stops being the fallback "someone manually reran it and it passed" step; MARVIN now does that itself and records the pattern for #967.

**Does a north star argue against it?** No — this is north star 1's "shed low-priority work, keep flying": a flaky check is noise, not a real break, and must not hold the only thing that matters (the merge queue).

## Decisions

<!-- marvin:decisions -->
### rerun-deadline: How long should MARVIN wait for a requested re-run (or one that never starts/gets cancelled with no runner, #1021) to resolve before giving up and opening "Main is red" anyway?
- [ ] A: 75 minutes (covers the slowest job's own 60-minute CI timeout plus buffer; same order of magnitude as the existing 90-minute silent-CI deadline from #1094) (Recommended)
- [ ] B: 30 minutes (tighter; risks calling a merely-slow-but-fine re-run "stuck")
- [ ] C: Reuse the exact existing `MAIN_CI_SILENT_MS` (90 minutes) instead of a second constant — one fewer number to tune, but slower to recover from a genuinely stuck re-run
<!-- /marvin:decisions -->

I'll implement against A as the default; the PR carries this block so Gil can change it with one click. (The flaky ticket's own labels — `flaky`, `priority:p2`, `ready-for-agent` — are a low-stakes, easily-relabelled default, not a real fork in design, so I'm not blocking on it as a Decision.)

## Tests first

From "How we'll try to break it" + Attacks:
1. **Re-run cancelled / never gets a runner (#1021):** `_main_rerun_deadline()` with a run stuck `status: "queued"`/`"cancelled"` on the *current* main head, past the deadline → opens the main-red ticket via `main_red.report()`, never treats it as green.
2. **A different check fails on the re-run:** attempt-2 verdict computed by `_verdict()` is `"red"` whenever *any* check failed, regardless of which one — test that attempt-2 red with a *different* failing job than attempt-1 still goes to the existing ticket path, never the flaky path (flaky is gated strictly on attempt-2 verdict `== "green"`).
3. **Two merges land while a re-run is in flight:** a newer push cancels the in-flight rerun via the existing `concurrency: cancel-in-progress` group → its `main-red` job (if it runs at all) sees `_verdict() == "unknown"` (cancelled) → no-op, unchanged from today; the *newer* commit's own run is what's judged.

Misuse the section didn't name:
4. Malformed/truncated `gh api .../actions/runs` JSON → `fetchMainRunStatus` throws → treated as unreachable (no rerun requested, `mainCi` left as `"failing"`, today's behavior as the safe fallback), never guessed as attempt 1.
5. No run found yet for `headSha` (Actions hasn't created it) → `fetchMainRunStatus` returns `null` → no rerun requested, no override.
6. `gh run rerun --failed` itself errors (outage, already-rerunning race) → `requestRerun` fails soft, logs, returns `false`; a later tick naturally retries since `attempt` is still `1`.
7. **Repeats/concurrency — two Macs' webhook-servers race on the same failure:** both read `attempt === 1` and both call rerun → second call errors/no-ops harmlessly (`requestRerun`'s fail-soft contract), never two main-red tickets, never two flaky tickets.
8. **Wrong permissions:** the pipeline's own `gh` token is itself unreachable/unauthorized for `actions:write` → `requestRerun` fails soft; `mainCi` stays `"failing"` (not overridden) so the gate still protects correctly, and the deadline fallback eventually opens the ticket — never silently stuck green.
9. **Stale state:** `_main_rerun_deadline()` re-reads main's *current* HEAD sha before acting; if a newer, unrelated commit has already superseded the stuck one, it does nothing (mirrors `healthCountsFor`'s "only the current commit counts").
10. **A person's mistake — manual re-run already used:** a run already on `attempt >= 2` (a human re-ran it from the GitHub UI) that then fails → `shouldRequestRerun` requires `attempt === 1` exactly, so no second auto-rerun; `report()`'s attempt-gate (`attempt != "1"`) opens the ticket immediately — "at most one re-run per commit" holds even when a human, not MARVIN, used the one re-run.
11. **A person's mistake — hand-filed red ticket:** a `bug`+`priority:p0`, non-`main-red`-labelled "Main red" ticket opened by hand during the grace window is untouched by any of this (per #1546, `is_red_ticket` already ignores it) — regression test that the new attempt-1 gate never reads or closes it.
12. **Pre-existing unrelated open main-red ticket:** attempt-1 green while an *old* ticket (from an earlier, already-fixed incident) is still open → closes it exactly as today (only the *red* branch changes for attempt 1, not green/close).
13. **Dependency failure in the flaky lookup:** `gh run view --attempt 1 --json jobs` (used to name which check recovered) itself errors on an attempt-2-green run → `record_flaky`/`report_flaky` fail soft (log and skip naming, or record `"unknown"`) but still correctly take the no-main-red-ticket path — a lookup failure must never regress into opening a red ticket for a run that actually passed.
14. Huge/>100 check-runs rollup on the already-existing `fetchMainCiStatus` path — unaffected, already paginated; add one regression test confirming the new `mainRerun`/override logic doesn't change that behavior.

## Task List

1. `lib/main_red.py`: add an `attempt` param to `report()` (default `os.environ.get("GITHUB_RUN_ATTEMPT", "1")`) and a matching `--attempt` flag to `main()` with the same default (so CI's existing unmodified call, with no `.github/workflows/ci.yml` edit, keeps working). Gate the red branch: `attempt == "1"` → return `{"state": "red", "ticket": None, "action": "awaiting-retry"}`, no `gh` calls; `attempt != "1"` → today's existing open/attach logic, unchanged.
2. `lib/main_red.py`: add `record_flaky()` (fail-soft append to `~/.claude/logs/flaky-tests.jsonl`, same JSON shape as `failure_log.js::recordFlaky` — `tests`, plus `sha`/`run1_url`/`run2_url`/`repo` in place of `pr_url`) and `report_flaky(tests, sha, run1_url, run2_url, repo, gh)` (search open `flaky`-labelled issues titled exactly `Flaky: {test}`; comment-or-create with labels `flaky`, `project:<repo short name>`, `priority:p2`, `ready-for-agent`).
3. `lib/main_red.py`: wire the attempt-2-and-green branch — fetch attempt-1's failed job names (`gh run view <run-id> --attempt 1 --json jobs`, run-id parsed from the existing `--run` URL), call `record_flaky()` + `report_flaky()` per job, skip (log only) if that lookup itself fails, and never touch the main-red ticket on this branch.
4. New `dashboard/webhook-server/main_rerun.js`: `fetchMainRunStatus(exec, repo, headSha)` (throws = unreachable, mirrors `fetchMainCiStatus`), `shouldRequestRerun(run)` (pure: `status==='completed' && attempt===1 && conclusion in {failure,timed_out}`), `requestRerun(exec, repo, runId)` (fail-soft).
5. `dashboard/webhook-server/merge_facts.js::createQueueLoader`: when `mainCi === 'failing'` for `engineRepo()`, call `fetchMainRunStatus`; on `shouldRequestRerun` call `requestRerun` and override `mainCi` to `'pending'` for this pass; compute a `mainRerun` fact (`'pending'` while `attempt>=2 && status!=='completed'`, else `'none'`); pass both into `mainStateFrom`.
6. `dashboard/webhook-server/merge_order.js`: accept/return `mainRerun` from `mainStateFrom()`; add the `"main: re-running a failed check"` reason, taking priority over the existing "main is red"/"CI is still checking main" reasons in `mergeOrder()` whenever `mainRerun === 'pending'`.
7. `lib/ticket_pipeline.py`: replace `_background_checks()`'s `pass` with a call to a new `_main_rerun_deadline()` side-step, logged via the existing `step(...)` calls in `_scan()` alongside `_owner_decisions()`/`_parked()`/`_retry_box_settles()`.
8. Implement `_main_rerun_deadline()` (in `lib/main_red.py` or a small new `lib/main_rerun_watch.py`): read main's live run status, require the run's head sha still equals main's current HEAD, compare the commit's age to `MAIN_RERUN_DEADLINE_MINUTES` (new constant, per the Decision above); past deadline on the current head with no resolution → call `main_red.report()` directly with `attempt="2"` and the attempt-1 failure results, opening the ticket.
9. Add the `MAIN_RERUN_DEADLINE_MINUTES` constant per the owner's answer to the Decision.
10. `CONTEXT.md`: add a dated entry ("Re-run main once before calling it red, 2026-12-10, marvin#1658") naming the `GITHUB_RUN_ATTEMPT` + external-rerun-trigger mechanism and explicitly recording that it was built with **no changes to `.github/workflows/`**, because of the two prior failed attempts.
11. Write/extend tests first (red, then implement to green): `lib/tests/test_main_red.py` (cases 2, 6, 10, 11, 12, 13), new `dashboard/test/main_rerun.test.js` (cases 3, 4, 5, 6, 7), extensions to `dashboard/test/merge_order.test.js`/a `merge_facts.test.js` (the `mainCi` override + `mainRerun` fact + new `HOLD_TEXT` entry, case 14), and a `lib/tests/test_ticket_pipeline.py` extension for `_main_rerun_deadline()` (cases 1, 8, 9).
12. Run the full Python + dashboard suites locally, open the PR carrying the Decisions block verbatim, and call out in the PR description that it touches zero `.github/workflows/` files (directly addressing both prior failed attempts' root cause).