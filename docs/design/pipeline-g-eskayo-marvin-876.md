Good, that matches the citation I planned. Now I have everything needed to write the plan.

## North-star fit

**Reuses:** `lib/job_catalog.py`'s shape — a small **hand-declared** roster (`JOBS`) plus a sweep (`waste()`) that derives everything checkable from that roster and live state (`_loaded_here()`'s `launchctl list`) — for keeping the *list of outside dependencies itself* a judgment call (CONTEXT.md Q5 already named the five: GitHub, Tailscale, ngrok, hosting, the Apple developer account) while everything downstream of that naming is computed, never hand-kept. `lib/accounts.py`'s `Account`/`ACCOUNTS` registry for the row shape (one declared entry per rented service, with an injectable `Ctx`/`run` for testability) — it already tracks GitHub, Tailscale and ngrok as exactly these services, just for credential liveness, not for "who depends on it, at what cost, with what fallback." `lib/independence.py`'s `record_day`/`_load_rows`/`report` (device+date-keyed JSONL, `fcntl` lock, atomic temp-replace, 30-day trend) for turning a point-in-time catalog into the "count and trend" Vitals needs — this is the established Vitals-prep shape (#875 built it for Independence; this ticket is its sibling). `lib/github_usage.py`'s existing `report()`/`summarize()` for the one dependency (GitHub) that already has real call-volume data, instead of building a second GitHub call-counter. `lib/fit_check.py`'s `outcome_check`/`incident_record_check` slot (a fact-check inserted into `run_checks`, flagged ⚠️ and only then judged) for enforcing "a PR that adds a new outside dependency says so in its north-star fit" — no new enforcement mechanism. No new persistence mechanism, no new concurrency primitive, no new cross-machine protocol: all already exist and are proven in this codebase.

**Simplest sufficient approach:** one module, `lib/outside_dependencies.py`. `DEPENDENCIES`: a 5-item hand-declared tuple (`github`, `hosting`, `tailscale`, `ngrok`, `apple-developer-account` — CONTEXT.md Q5's own list), each carrying only what genuinely requires a person's judgment: `cost`, `fallback`, and the literal host/CLI strings that identify it in code (someone still has to say "`api.github.com` and the `gh` CLI mean GitHub"). Everything else is derived: `dependents(dep)` greps the repo (`git grep -l -F`, no new tool) for those strings and cross-references `job_catalog.JOBS`'s text fields for a case-insensitive mention — so a PR that adds a new caller changes the derived list with zero catalog edits (AC1). `usage(dep)` reports real numbers only where they exist (`github_usage.report()` for GitHub); every other dependency honestly reports "not enough data yet" — the same discipline #875 used for the four kinds it couldn't wire, rather than fabricating a count. Unlike independence.py, the daily ledger here does **not** need per-device merging: `catalog()`'s answer depends only on the checked-out repo (identical across Macs at the same commit), so the ledger is a single date-keyed row, not device+date — a deliberate simplification, not a missed case.

**Where it spends/saves:** tiny. Five declared rows; `dependents()` is a handful of `git grep` calls once a day (not per-request); the ledger is one JSON row/day, capped the same way independence's is. No new daemon — rides the existing daily-sweep job pattern.

**More capable, not more passive:** answers a question Vitals needs and nobody can currently answer by reading code: which rented services would stop MARVIN cold, who actually uses each one today, and whether that count is moving the direction CONTEXT.md says it should (down). It doesn't take a decision from Gil — cost and fallback stay declared, his calls, not computed guesses.

**Checking the ticket's framing against the code:** "hosting" isn't generic here — it's concretely GitHub Pages (`lib/site_deploy.py`, the `github-pages` environment, `site.yml`'s deploy job). It and "GitHub" (the API/token facet `accounts.py` already checks: `github-token`, `gh-login`, `marvin-bot`) are the same provider but CONTEXT.md lists them as two separate Q5 bullets, so they stay two declared entries — not a design choice this ticket introduces.

## Decisions

None needed. CONTEXT.md's Q5 already names the five dependencies and the direction (lower over time). Treating GitHub and hosting as two entries, and sourcing "hosting" as GitHub Pages, follows directly from the existing decision and code, not a new judgment call.

## Tests to write first

In `lib/tests/test_outside_dependencies.py` (pattern: `tmp_path` fixtures + monkeypatch/injectable callables, matching `test_independence.py`/`test_job_catalog.py`):

From the ticket's "How we'll try to break it":
1. A dependency referenced only by a job that runs on one machine (e.g. `ngrok`, `job_catalog.JOBS` has no entry naming it today, but `accounts.py`'s `needed=lambda ctx: ctx.primary` scopes it to the Mini): `dependents()` still reports it, tagged with the machine(s) it was found on, and is never dropped just because it's absent elsewhere, nor misreported as present everywhere.
2. A provider that is Independence's territory, not an outside dependency (Claude/Anthropic — `api.anthropic.com` sits in the very same files, e.g. `accounts.py`, right next to `github.com`/`tailscale`): never appears in `DEPENDENCIES`, and matching is by each dependency's own exact host/CLI strings, not "the file also talks to a network" — a file mentioning both never gets attributed to the wrong dependency.

Misuse the ticket's list didn't name:
3. A declared dependency whose strings match nothing in the repo today (stale entry, or declared ahead of any real caller): `dependents()` returns empty lists, not an error, and the entry still appears in `catalog()` — "not enough data," never silently dropped.
4. `git grep` fails (not a git repo, git missing, timeout): `dependents()` degrades to empty lists for that dependency, never raises; `catalog()` still returns the other four rows.
5. Two processes writing today's ledger row at once (threaded, mirroring `test_independence.py`'s concurrency test): the ledger ends with exactly one well-formed row for today.
6. Rerunning `daily()` twice the same day: idempotent overwrite (one row), not an appended duplicate that would double the trend.
7. A long ledger history: `report(days=30)` reads only the last 30 days, bounded.
8. A missing/unreadable ledger file: `report()` returns "not enough data," never a fabricated zero.
9. `fit_check.new_dependency_check`: a diff that doesn't touch `lib/outside_dependencies.py` returns `None` (most PRs).
10. A diff that edits an existing entry's `cost`/`fallback` (no new id added) returns `None` — editing isn't adding.
11. A diff that adds a new id and the PR's North-star fit section names it (case-insensitive, by id or label): passes (✅).
12. A diff that adds a new id and the fit section says nothing about it: flagged (⚠️), same severity class as `outcome_check`, judged only when flagged.
13. GitHub's `usage()` when `github_usage.report()` itself has no recent calls (fresh install): "not enough data," never a fabricated 0 — confirm against `github_usage`'s own existing empty-state behavior rather than reinventing it.

## Task List

1. `lib/outside_dependencies.py`: declare `Dependency` (id, label, hosts, clis, cost, fallback) and `DEPENDENCIES` with exactly the 5 CONTEXT Q5 items (github, hosting, tailscale, ngrok, apple-developer-account), sourcing `cost`/`fallback` from the ADRs already read (e.g. Apple dev account's fallback cites ADR 0004's free-tier AltStore path, superseded by ADR 0041; GitHub/hosting note no fallback, ADR 0060/0071).
2. `_git_grep(strings, run=subprocess.run) -> list[str]`: files matching any literal string via `git grep -l -F -e ...`, excluding `lib/tests`, `dashboard/test`, `node_modules`, `.git`; empty list (never an exception) on any failure. Tests #4.
3. `_catalog_jobs(dep) -> list[dict]`: case-insensitive scan of `job_catalog.JOBS`'s text fields (`reporter`, `healthy`, `consumer`, `review`) for the dependency's label/hosts/clis, returning `{"job": name, "machine": ...}` — no hand-kept job↔dependency map.
4. `dependents(dep) -> {"files": [...], "jobs": [...]}`: union of 2+3, sorted, deduped. Tests #1, #2, #3.
5. `usage(dep) -> dict`: `github_usage.report()`-backed for `github`; `{"calls": "not enough data yet"}` for the other four. Test #13.
6. `catalog() -> list[dict]`: one row per `DEPENDENCIES` entry with id, label, cost, fallback, `dependents()`, `usage()` — what the CLI and a future Vitals card both read.
7. Ledger: `record_day(date, path=LEDGER_PATH)` writing `{date, count, by_dependency: {id: dependents-count}}`, same-day-overwrite/different-day-append + `fcntl` lock (date-keyed only, no per-device merge — simpler than independence.py because `catalog()` doesn't vary by machine); `_load_rows`/`trend(days=30)` mirroring `independence._load_rows`/`report`'s bounded-window, missing-file-tolerant shape. Tests #5, #6, #7, #8.
8. CLI: `outside_dependencies.py list` (catalog), `outside_dependencies.py daily` (wrapped in `job_events.job_run`, writes today's row), `outside_dependencies.py report --days 30`, matching `independence.py`'s CLI shape.
9. `lib/job_catalog.py`: add an `"outside-deps-ledger"` entry (`machine: "both"`, `goal: "ns1"`, `reporter: "outside-deps-ledger.jsonl"`, `healthy: "a daily row recorded"`, `consumer: "a future Vitals outside-dependency card"`).
10. `lib/fit_check.py`: add `new_dependency_check(worktree, base) -> dict | None` (diff `lib/outside_dependencies.py` base→HEAD; `None` unless a new `DEPENDENCIES` id was added; then check the fit section names it) and wire it into `run_checks`/`report()` alongside `outcome_check`/`incident_record_check`. Tests #9–#12.
11. Run the new test file plus `lib/tests/test_job_catalog.py`, `lib/tests/test_fit_check.py`, `lib/tests/test_independence.py`, `lib/tests/test_github_usage.py` to confirm no regressions in the modules touched.