## North-star fit

**Reuses:**
- `lib/github_usage.py` — `display_name()`/`group_of()` for naming callers, `read_jsonl()` for skip-bad-lines parsing, the `summarize()`/`report()` split (pure aggregation vs. I/O-backed wrapper), and the already-synced `device` column (`lib/history_store.py`'s `gh_calls` view, `_last_ts`/`hs.tail_since` merge-tail pattern from `_with_local_tail`) for the "per machine" half of the ask — no new sync mechanism needed, the outbox→store pipeline (ADR 0066) already carries `gh-calls` cross-machine.
- `bin/gh`'s existing plug-in gate pattern (`decisions_check.gate`, `pr_ticket_check.gate`, imported via `sys.path.insert(...,"lib")` + `try/except ImportError: pass`) and its single already-locked `_State()` read-modify-write at the end of `main()` — the budget check rides inside that one existing flock cycle instead of opening a second one.
- `lib/dispatch_concurrency.py`'s config shape (`DEFAULTS`, `validate()` that falls back field-by-field, `load()` that fails open) as the template for `config/gh_budget.json` + `lib/gh_budget.py`.
- `bin/marvin-plan-usage` / `bin/marvin-chats`'s thin-bash-wrapper-exec's-a-lib-module convention for the new `bin/marvin-gh-calls`.

No new file is added without one of these precedents; the only genuinely new pieces are `lib/gh_budget.py` (budget shares + per-minute counting — nothing else does this) and the `recent`/`recent_report` functions in `github_usage.py` (a minute-windowed sibling of the existing hour-windowed `report()` — doesn't fit the existing hourly cache, which is deliberately coarse).

**Simplest sufficient approach:** flat calls-per-minute shares per caller (no fractions-of-a-total abstraction — GitHub's own allowance-floor concept already exists separately via `_budget()`/`BUDGET_FLOOR` and shouldn't be duplicated). The warning rides inside the call that's already being logged (no second file, no second lock cycle). The 30-minute fixture test runs against the aggregation function directly with injected rows — no database needed for the core correctness check.

**Spends/saves:** spends one extra `_State` dict key + one tiny JSON read per `gh` call (budgeted to stay under 5 ms, measured at the pure-function level rather than via flaky subprocess timing). Saves tokens/time everywhere downstream: this is the "before" measurement #1463's other three slices need, and the warning turns "nobody can say who's bursting" into a one-line answer without hand-parsing logs.

**Phone-OS direction:** N/A directly — this is plumbing/observability, not a user-facing surface.

**More capable or more passive:** more capable — Gil (and the next three slices) get a number instead of a guess, and a budget file he can retune directly.

## Tests first

In `lib/tests/test_gh_budget.py` (new, pure functions — mirrors `test_gh_gate.py`'s style for `decide`/`after_refusal`):
1. A caller under its share → no warning, count increments.
2. A caller over its share → exactly one warning, and the state marks that (caller, minute) as warned.
3. Same caller, same minute, more calls over the share → **no second warning** (dedup by minute bucket) — the literal "burst log" acceptance criterion.
4. The minute rolls over → the caller's count resets and a fresh over-share call warns again (not suppressed forever).
5. Unknown/unlisted caller → falls back to `default_share_per_minute`.
6. `config/gh_budget.json` missing → `load()` returns `DEFAULTS`, no exception.
7. `config/gh_budget.json` present but malformed (`{nope`, wrong types, negative share, non-dict `shares_per_minute`) → `validate()` keeps/falls back field-by-field, never crashes, never blocks.
8. `config/gh_budget.json` unreadable (bad permissions) → same fail-open behavior (misuse: wrong permissions).
9. Concurrent callers (threads driving `record()` through real `_State` flock in a temp HOME) → total increments match total calls, no lost update, no corruption (repeats/concurrency).
10. Timing: `gh_budget.load()` + `gh_budget.record()` averaged over N iterations stays under 5 ms (the "<5ms" acceptance criterion, measured at the function level so it isn't dominated by subprocess noise).

In `lib/tests/test_gh_gate.py` (extend):
11. End-to-end: a caller that bursts past its share through the real gate writes one `_say` warning line and one `"budget_warning"` field in `gh-calls.jsonl`, not one per call, across repeated `_run()` calls in the same minute (integration version of #2/#3).
12. The warning never changes `rc` or blocks the real `gh` call (this slice "changes no caller" — a bursting caller still gets its answer).
13. A gate with no `lib/gh_budget.py` importable (simulated `ImportError`) still runs calls normally (same `except ImportError: pass` safety net already proven for the other plug-ins).

In `lib/tests/test_github_usage.py` (extend) for the new `recent`/`summarize_recent`/`recent_report`:
14. **The 2,750-calls/30-minutes fixture** (built from the PRD's own per-caller breakdown — dashboard ~360, ticket_queue ~200, ticket_pipeline ~230, dashboard-webhook ~135, laptop's ticket_queue ~150, rework_status ~70, dashboard ~60, "…" filler calls) → `summarize_recent` per-caller counts equal a hand count over those exact numbers.
15. A malformed/truncated line in the log is skipped (not counted as a call) while every valid line around it still counts correctly, and the report never raises (reuses `read_jsonl`'s skip behavior + the half-written-last-line case already proven in `test_github_usage.py`).
16. Empty/missing log → an empty report (0 calls), no crash (bad/empty input).
17. A call timestamped a little in the future (clock-skewed peer, as in the existing hourly test) still lands inside the window, not dropped.
18. Calls older than the window are excluded even when the log also holds very old rows (bounded by window, not file size — large/huge-log case).
19. Per-machine: rows loaded into the history store under two different `device`s report as two separate machine buckets, each with its own correct per-caller counts (the "per machine" half of the ask), reusing `_db_with`'s existing test harness.
20. This machine's not-yet-loaded tail (rows newer than the store's last loaded timestamp for this device) still shows up in `recent_report`, and once the store catches up those same rows are never double-counted (mirrors `test_newest_calls_shown_from_the_log_are_never_counted_twice_once_the_database_catches_up`).
21. History store missing/corrupt → `recent_report` falls back to the raw local log instead of crashing (dependency failure).
22. CLI: `github_usage.py recent` with a bad `--minutes` (non-numeric, negative, zero) → a clear error, not a traceback (a person's mistake); existing no-arg `github_usage.py` behavior (hourly JSON report) is unchanged (back-compat/regression guard — `test_cli_prints_json` must keep passing untouched).
23. Calling `recent_report` twice in a row is read-only: neither `gh-gate.json` nor the logs are mutated by reading the report (repeats).

## Task List

1. Add `config/gh_budget.json` with seed per-caller shares derived from the PRD's measured per-minute rates (rounded up with headroom) plus a `default_share_per_minute` for unlisted callers.
2. Add `lib/gh_budget.py`: `DEFAULTS`, `validate()`, `load()` (fail-open, `dispatch_concurrency.py`-style), `share_for(caller, config)` (normalizes via `github_usage.display_name`), and the pure `record(state, caller, now, config) -> (new_state, warning_or_None)` with per-minute bucketing and once-per-(caller, minute) dedup.
3. Write `lib/tests/test_gh_budget.py` (tests 1–10 above) against step 2, before wiring it into the gate.
4. Wire `gh_budget.record` into `bin/gh`'s existing end-of-`main()` `with _State() as st:` block (new `st["caller_budget"]` key, distinct from the existing `st["budget"]` GraphQL-allowance cache), emitting the warning via `_say()` and folding it into the one `_log(...)` row already written for that call — guarded by `try: import gh_budget / except ImportError: pass`, matching the other plug-ins.
5. Extend `lib/tests/test_gh_gate.py` with tests 11–13.
6. Add `summarize_recent(calls, now, minutes)` and `recent_report(minutes, now, db, device, local_calls)` to `lib/github_usage.py`, reusing `display_name`/`group_of`, `read_jsonl`, `_last_ts`, `hs.tail_since`, and the `gh_calls` view, querying across every `device` (deliberately not filtered to one, unlike `report()`).
7. Extend `github_usage.py`'s `main(argv)` with a `recent [--minutes N] [--json]` subcommand (default: human-readable text; `--json` for machines), leaving the existing no-arg JSON behavior untouched.
8. Add `bin/marvin-gh-calls` as a thin wrapper exec'ing `github_usage.py recent "$@"`.
9. Write/extend `lib/tests/test_github_usage.py` with tests 14–23, including the 2,750-call fixture built from the PRD's own numbers.
10. Run the full Python suite (per the "full suites before a hand-merge" rule) and confirm the `<5 ms` timing test and the concurrency test are stable, not flaky, before opening the PR.