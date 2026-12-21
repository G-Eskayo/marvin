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