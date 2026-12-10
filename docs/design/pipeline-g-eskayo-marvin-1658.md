## North-star fit

**Reuses:** `lib/main_red.py`'s existing `report()`/`_verdict()`/`ticket_body()`/`_mentions()`/`_ensure_label()` (the whole red/green ticket lifecycle), the CI workflow's existing `main-red` job (`if: always()`, `needs: [rules, python-tests, dashboard-tests]`) in `.github/workflows/ci.yml:99-122`, and the dashboard's existing main-CI read path (`fetchMainCiStatus`/`ciState` in `merge_facts.js`/`ci_status.js`, `mainStateFrom` in `merge_order.js:69-83`, the reason-text builder at `merge_order.js:266-268`). For the flaky-test-name extraction I reuse the exact regex shapes already proven in `dashboard/webhook-server/failure.js:99-101` (`FAILED \S+`, `ERROR \S+`, `FAIL .+`), re-implemented in Python since this runs inside `lib/main_red.py` (a CI-side Python script), not Node. For per-test ticket filing I reuse the label/body/dedupe shape `report()` already has for the singleton main-red ticket, generalized to one ticket per test name, and the labels named in #967 (`bug`, `ready-for-agent`, `project:marvin`).

**Why this is the simplest sufficient approach — correcting the ticket's own suggested mechanism:** the ticket proposes waiting for the rerun "trigger-based... workflow_run completion or the webhook." Both of those would be *new* infrastructure. CONTEXT.md's recorded decision ("Triggers over polling", 2026-10-03) already rejected real GitHub webhooks for this repo — no public URL; the one static ngrok domain belongs to Marlin — so "the webhook" isn't actually available. A `workflow_run`-triggered second workflow would work, but it's unnecessary: GitHub's own "re-run failed jobs" (`gh run rerun <run> --failed`) already reruns a failed job **and every job that depends on it**, even if that dependent job succeeded. `main-red` has `needs: [rules, python-tests, dashboard-tests]` and `if: always()`, so it is itself rerun automatically as part of attempt 2 — no new workflow, no polling, no webhook, nothing to wait on. The script just runs a second time, told which attempt it's on (`$GITHUB_RUN_ATTEMPT`). This is strictly cheaper than either option the ticket names while still being 100% trigger-based (GitHub's own job-dependency re-execution *is* the trigger).

**Where it spends/saves:** zero new processes, zero new polling loops, zero new workflow files. The only new GitHub API calls are: one `gh run rerun --failed` (only on a genuine attempt-1 failure), and, only on the rare "rerun came back cancelled" path, one `gh api .../commits/main` staleness check plus one log fetch per failed job to name the flaky test(s). The dashboard-side "re-running" label reuses the existing per-tick CI read (no new call) by remembering, in the existing `createQueueLoader` closure, that this head's CI was last seen `failing` before it went `pending` again.

**Phone-OS direction:** indifferent — this is pipeline plumbing, not a user-facing capability.

**More capable or more passive:** more capable — Gil stops being paged for a class of incident (minute-boundary flakes, #1021-style no-runner stalls) that a mechanical retry already resolves; genuine breaks still open the p0 ticket exactly as today, so nothing is swept under the rug.

## Design, resolved concretely

1. **`.github/workflows/ci.yml`** — `main-red` job: add `actions: write` to its `permissions:` block (needed for `gh run rerun`). Pass two new args to the "Report main's state" step: `--attempt "$GITHUB_RUN_ATTEMPT" --run-id "$GITHUB_RUN_ID"`.

2. **`lib/main_red.py`** — `report()` grows an `attempt: str = "1"` and `run_id: str | None = None` parameter, and `main()` forwards the new flags.
   - `attempt == "1"`, state `red`: instead of filing a ticket, call `gh run rerun <run_id> --failed` (best-effort — swallow/log a non-zero exit, e.g. a duplicate or already-running rerun; GitHub's own rerun endpoint already refuses overlapping reruns, which is what gives "at most one re-run per commit" for free). Return `{"state": "red", "ticket": None, "action": "rerun-triggered"}`. Nothing is filed yet.
   - `attempt == "1"`, state `green`/`unknown`: unchanged, today's exact behaviour.
   - `attempt >= "2"` (the rerun's own completion, running as the *same* `main-red` job on its second execution): `needs`'s `toJSON` now reflects attempt 2's own job outcomes (GitHub carries over the untouched jobs' attempt-1 results and supplies fresh results only for the jobs that reran) — so `_verdict()` on this `results` already tells us the rerun's true outcome, no new plumbing needed:
     - state `green` → **flaky, not red.** File/update one "Flaky: `<test>`" ticket per test that failed on attempt 1 (labels `bug`, `ready-for-agent`, `flaky`, `project:marvin`), linking both run URLs (`run_url` with `/attempts/1` and `/attempts/2` appended). Test names come from a new `_attempt1_failing_tests(gh, repo, run_id)`: list attempt 1's jobs (`gh api repos/{repo}/actions/runs/{run_id}/attempts/1/jobs`), fetch each failed job's log (`gh api repos/{repo}/actions/jobs/{id}/logs`), and apply the same `FAILED \S+` / `ERROR \S+` / `FAIL .+` line patterns `failure.js` already uses. A test already seen on an earlier flaky ticket for this title gets a comment, not a duplicate (reuses `_mentions`'s shape, keyed by the test's exact title instead of by label).
     - state `red` → today's exact ticket logic (open-or-attach, `ticket_body`, p0/bug/ready-for-agent/main-red), unchanged.
     - state `unknown` (cancelled/skipped — e.g. #1021's no-runner case, or GitHub's own `concurrency: cancel-in-progress` preempting this run because a newer commit already landed): fetch main's *current* head (`gh api repos/{repo}/commits/main --jq .sha`). If it no longer matches `sha`, this run is stale/superseded — do nothing (a newer push's own report now governs main's state, exactly like today's "unknown" handling for an ordinary cancelled run). If it still matches, this is a genuine stuck/no-runner rerun: treat as `red`, naming the cancelled/skipped job(s) in `ticket_body`'s `failed` list (e.g. `"Python tests (no runner)"`).

3. **`dashboard/webhook-server/merge_facts.js`** — `createQueueLoader`: add one closure-level `Map` (headSha → "was last seen failing"). Each tick, after computing `mainCi` for `headSha`: if `mainCi === 'failing'`, mark it; if `mainCi === 'pending'` and it was marked, pass `rerunning: true` into `mainStateFrom`; any other `headSha` clears the map (only the current head's flag is ever kept — no new API call, no unbounded growth).

4. **`dashboard/webhook-server/merge_order.js`** — `mainStateFrom()`: accept/return `rerunning`. The reason-text builder (`merge_order.js:266-268`): when `main.pending && main.rerunning`, say `"main: re-running a failed check"` instead of `"CI is still checking main"`.

No Decisions section: every choice above either follows an explicit instruction already in the ticket (rerun once, cancelled-after-no-runner counts red, flaky tests named with both runs) or an already-recorded repo decision (no real webhooks; GitHub CI is main's sole judge, ADR 0064 amendment). Nothing here is a judgment call for Gil to pick between.

## Tests to write first

**Python (`lib/tests/test_main_red.py`, extending the existing `FakeGh` fixture):**
1. Attempt 1, red → calls `gh run rerun <run_id> --failed` exactly once, files no ticket, returns `action: "rerun-triggered"`.
2. Attempt 1, red, `gh run rerun` exits non-zero (already rerunning / duplicate trigger) → swallowed, same result, never raises, never files a ticket. (Several triggers arrive → at most one rerun.)
3. Attempt 2, rerun passed (green) → no main-red ticket opened; one "Flaky: `<test>`" ticket opened per attempt-1-failing test, body links both attempt URLs; labels are exactly `bug, ready-for-agent, flaky, project:<repo>`.
4. Attempt 2, same test flakes again later → comments on the existing "Flaky: `<test>`" ticket instead of opening a duplicate (mirrors `test_a_second_red_push_adds_to_the_open_ticket_instead_of_opening_another`).
5. Attempt 2, rerun still fails the *same* test → today's exact "Main is red" ticket (open-or-attach), unchanged.
6. Attempt 2, rerun fails a *different* test than attempt 1 failed → still "Main is red" (red, not flaky) — proves classification is attempt-2's own job conclusion, never a name-diff against attempt 1.
7. Attempt 2, rerun cancelled (no runner, #1021), and main's current head still equals this commit → red, naming "`<job>` (no runner)".
8. Attempt 2, rerun cancelled, but main's current head has already moved on (a newer push preempted it via `concurrency: cancel-in-progress`) → does nothing (stale/superseded), never opens a ticket for an old commit.
9. Attempt 2, rerun fetch of main's current head throws (GitHub unreachable) → never guesses green or red; logs and does nothing rather than filing a wrong ticket.
10. Log-fetch for attempt 1's failing tests: malformed/empty log, a log with no recognizable `FAILED`/`ERROR`/`FAIL` lines, a log over 15 names (cap, matching `failure.js`'s `.slice(0, 15)`), and duplicate names across two jobs (de-duplicated) — never crashes, always returns a (possibly empty) list.
11. A corrupt/missing `gh api` response anywhere in the attempt-2 path (malformed JSON, HTTP error) → fails loud enough to not file a wrong ticket, but never crashes the CI job (matches `report()`'s existing "throws vs. none" contract).
12. `attempt` missing/garbage (not "1"/"2"/digits) from a hand-edited workflow dispatch → treated as `>= 2` (report, never auto-rerun) rather than silently rerunning forever.
13. CLI wiring test (extends `test_ci_reports_main_after_every_push_to_it_with_every_checks_result`): `ci.yml`'s `main-red` job has `actions: write` in its permissions and passes `--attempt`/`--run-id`.

**JS (`dashboard/test/merge_queue_main_state.test.js` / a new `merge_facts` test):**
14. `mainStateFrom({..., rerunning: true})` → `pending: true`, and the reason text in `merge_order.js` is `"main: re-running a failed check"`.
15. Queue loader: `mainCi` sequence `failing → pending` for the *same* head sha sets `rerunning: true` on the next tick; `pending → pending` with no prior `failing` for this head does not.
16. Queue loader: head sha changes between ticks (a new commit landed) → the "was failing" flag is dropped; the new head is plain `"CI is still checking main"`, not `"re-running"` (covers "two merges land while a re-run is in flight" for the display).
17. `rerunning` flag never survives a process restart (fresh closure) — reported as plain pending, not a crash or a stuck "re-running" label.

## Task List

1. `.github/workflows/ci.yml`: add `actions: write` to `main-red`'s `permissions`; pass `--attempt "$GITHUB_RUN_ATTEMPT" --run-id "$GITHUB_RUN_ID"` to the report step.
2. `lib/main_red.py`: thread `attempt`/`run_id` through `report()`/`main()`; on attempt 1 + red, call `gh run rerun <run_id> --failed` instead of filing a ticket (swallow a non-zero exit).
3. `lib/main_red.py`: on attempt ≥ 2 + red/green, keep today's exact red-ticket path; on green, add the per-test "Flaky: `<test>`" file-or-comment path (new `file_flaky()`/`_attempt1_failing_tests()` functions), reusing `_ensure_label`/`_mentions`-style dedupe.
4. `lib/main_red.py`: on attempt ≥ 2 + unknown (cancelled/skipped), add the main-head staleness check and the "no runner → red" override.
5. `lib/tests/test_main_red.py`: write tests 1–13 above against the extended `FakeGh`.
6. `dashboard/webhook-server/merge_facts.js`: add the per-head "saw failing" tracking in `createQueueLoader`, threading `rerunning` into `mainStateFrom`.
7. `dashboard/webhook-server/merge_order.js`: add `rerunning` to `mainStateFrom`'s signature/return and to the pending reason text.
8. `dashboard/test/merge_queue_main_state.test.js` (+ a `merge_facts` test file if the loader tests don't fit there): write tests 14–17.
9. Run the full Python + dashboard suites locally before opening the PR (per "Full suites before a hand-merge" — this changes CI's own gate logic, so a broken main here is especially expensive).