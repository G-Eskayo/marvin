Now I have everything needed to produce the plan.

## North-star fit

Reuses, rather than invents, four existing patterns:
- **Ledger storage**: `lib/disk_ledger.py`'s `append_entry()`/`run_daily_ledger()` — append-only JSONL, keyed by `(device, date)`, idempotent same-day overwrite, single-flight `flock`. I extend the key to `(device, repo, date)`.
- **Credential/permission surfacing**: `lib/accounts.py`'s `Account` dataclass + `ACCOUNTS` tuple + `check_one()` — a new `Account` entry reads a cached state file the collector already wrote, rather than making a second live call (cheaper, and keeps "failed" semantics consistent with every other credential).
- **Engine/instance split** (ADR 0071): the list of repos to track and the "launch moments" dates are private data, so they live in `instance.path("config", "traffic.json")` via `lib/instance.py`'s `instance_dir()`/`path()`, the same mechanism `lib/pr_images.py:ui_paths_for()` uses for per-project instance config. Engine code never hardcodes a repo name.
- **Dashboard plumbing**: `dashboard/electron/main/usage_report.js` (shell out to a `lib/*.py` CLI, parse JSON, return over IPC) and `GithubView.jsx`'s existing inline-SVG chart primitives (`Columns`, `Highlight`, the 760-wide viewBox) — a new, thin, parallel file rather than forcing traffic data through the dual-machine ssh-merge model `usage_report.py` uses for the gate's call log (that model answers "what did each Mac do", traffic answers "what did GitHub see", a different question).
- **Scheduling**: `config/jobs/tidy-agent.json`'s portable job-definition shape (rendered to launchd/systemd by `job_units.py`, ADR per marvin#911), not a hand-written plist — plus a `lib/job_catalog.py` `JOBS` entry so the job isn't flagged as uncatalogued.

Simplest sufficient approach: no new database. `~/.claude/logs/github-traffic.jsonl` is small (one record per tracked repo per day) and GitHub's own trailing-14-day arrays already give free backfill — no need for the history-store/SQLite machinery (ADR 0066/0080), which exists for high-volume streams that need fast range queries; this is daily, do-nothing-clever is correct here. All calls go through `bin/gh` (the gate), so rate-limit handling, cooldown and budget are free.

Token cost: all deterministic Python/JS, no model calls, matching the ticket's own stated fit. Leaves the user more capable: Gil gets a before/after view across launches that GitHub itself throws away after 14 days, without having to remember to check it.

## Tests to write first

In `lib/tests/test_github_traffic.py` (mirroring `test_disk_ledger.py` and `test_accounts.py`'s fixture style):

1. **Missed week, backfill + honest gap** — fake `views`/`clones` responses carrying 14 daily entries; feed them in after a simulated 7-day local gap and assert every day inside the 14-day window is upserted, while a day the ticket needs but that's *older* than the window (simulate a 20-day-silent machine) is written as an explicit `{"gap": true, "reason": ...}` entry, never a fabricated/interpolated value.
2. **Token without push access** — fake `gh api traffic/views` returning 403; assert the collector writes a per-repo access-state record, and a new `accounts.check_github_traffic_access()` reads that cached record (no second live call) and returns `state: "failed"` naming the repo, following `check_one()`'s existing contract.
3. **Same day twice** — run the collector's `append_entries()` twice with identical `(device, repo, date)`; assert exactly one entry for that key, latest data wins (mirrors `test_append_entry_idempotent_same_day`).
4. **Repo renamed or made private** — fake 404 for one configured repo among several; assert that repo's day is recorded as not-measured with a clear reason, the run doesn't crash, and the *other* configured repos still get written.
5. **GitHub's rate limit** — fake `bin/gh` exiting 75 (`DEFERRED_RC`) for one repo's call; assert the run skips just that repo this cycle, logs it with wording that won't trip `job_report.py`'s `ERROR_SKIP_RE`/`REFUSING_RE` (a deferred call is not a failure), and the overall run still reports success.
6. **Bad/malformed input** — `gh api` returns truncated/non-JSON output for one repo; that repo errors out, others still complete. A corrupted existing ledger line (one bad JSON line) is skipped on read, not fatal (mirrors `disk_ledger`'s `except json.JSONDecodeError: pass`).
7. **Empty input** — `traffic.json` missing or `{"repos": []}`; the job is a no-op logged as "skipped: no repos configured" (a legitimate pass, not a failure).
8. **Huge input** — a repo whose `popular/referrers`/`popular/paths` responses are at GitHub's max (10 entries each); ledger entry stays bounded and writes cleanly.
9. **Each dependency failing** — real `gh` absent/unreachable (collector logs and continues); `traffic.json` present but malformed (`"repos": "G-Eskayo/marvin"` as a bare string, or a slash-less entry) — bad entries are rejected individually with a clear log line, valid entries in the same file still run (instance config tolerance, matching `instance.py`'s "missing/corrupt reads as blank, never crash").
10. **Repeats and concurrency** — two overlapping invocations of the daily run: the second observes the held lock and returns at once writing nothing (mirrors `test_two_overlapping_runs_the_second_returns_at_once_and_writes_nothing`); the lock is held across processes and isn't left stale after a crash (mirrors `test_a_run_that_crashed_does_not_leave_the_lock_held`).
11. **Wrong permissions** — ledger path/parent not writable; the run fails loudly (non-zero/logged), never silently drops the day's data.
12. **Stale state** — the access-state file the Account check reads is older than the job's own schedule (job hasn't run in days); `check_github_traffic_access()` reports `unreachable`/stale rather than presenting old pass/fail as current (mirrors `accounts.py`'s unreachable-vs-failed distinction).
13. **A person's mistakes** — `traffic.json` with duplicate repo entries, or a repo listed twice with different casing, doesn't double-count or double-call.

Dashboard side (JS, mirroring `dashboard/test/github_reads.test.js` style): fetch failure → card shows "unreachable", not a blank/crash; zero-repo config → card shows an empty, honest state, not an error.

No **Decisions section**: every repo/launch-moment choice is data the owner enters into the private instance config himself, not a design fork; where the card lives (existing "GitHub" Metrics tab, not a new top-level tab) and where storage lives (JSONL ledger, not the SQLite history store) are ordinary engineering calls with an existing precedent to follow, not judgment calls for Gil.

## Task List

1. `lib/github_traffic.py`: config loader (`instance.path("config", "traffic.json")`, tolerant of missing/malformed per `instance.py`'s rule) for `repos` and `launch_moments`.
2. `lib/github_traffic.py`: per-repo fetch via `bin/gh api` (views, clones, popular/referrers, popular/paths, stargazers_count), classifying 200/202/403/404/non-JSON/deferred(75) outcomes.
3. `lib/github_traffic.py`: `append_entries()` — JSONL ledger at `~/.claude/logs/github-traffic.jsonl`, keyed `(device, repo, date)`, idempotent overwrite-by-day, honest gap markers beyond the 14-day window, reusing `disk_ledger.py`'s lock/overwrite shape.
4. `lib/github_traffic.py`: `run_daily_traffic()` — single-flight flock entry point, per-repo isolation (one repo's failure never blocks another), writes the access-state file for the Accounts check.
5. `lib/accounts.py`: add `check_github_traffic_access()` and a new `Account("github-traffic-access", ...)` entry reading the cached state file; wire staleness handling.
6. `lib/job_catalog.py`: add the `github-traffic` entry (machine `mini`, goal `ns1`, reporter, healthy, consumer).
7. `config/jobs/github-traffic.json`: portable job definition (daily calendar schedule, low priority), following `tidy-agent.json`'s shape.
8. `lib/github_traffic.py`: `report()`/summary builder for the dashboard (per-repo time series + launch moments), analogous to `github_usage.report()`.
9. `dashboard/electron/main/github_traffic.js` + new `metrics:githubTraffic` IPC handle in `index.js` + `preload/index.js` exposure, mirroring `usage_report.js`.
10. `dashboard/src/components/GithubView.jsx` (or a new `GithubTrafficCard.jsx` composed into it): views/clones chart with launch-moment markers, reusing the existing inline-SVG chart primitives; repo selector if more than one repo is configured.
11. Write all tests from the tests-first list above (`lib/tests/test_github_traffic.py`, `lib/tests/test_accounts.py` additions, a dashboard JS test file).
12. Update `docs/adr/` with a short ADR if the design review surfaces a decision worth recording (e.g., JSONL-not-SQLite); otherwise a CONTEXT.md glossary note for "launch moments"/"traffic ledger" terms.