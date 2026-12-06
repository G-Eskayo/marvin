Good, confirmed. Now writing the full plan.

---

## North-star fit

**Reuses before adding anything new:**
- `lib/metrics_registry.py` (`record()`, `latest()`, `compare()`, `index()`) — the exact baseline/current/trend storage this ticket needs already exists and already stores `{value, higher_is_better}` per metric name, append-only, per-machine. I will *not* touch this file; the value-metrics catalogue is a new client of it, same as route-classifier benchmarking already is.
- `dashboard/src/components/MetricsScorecard.jsx` + `SubsystemDrilldown.jsx` (`MetricChart`) — a card-per-subsystem view and a trend-chart-with-direction-arrow per metric are already built and already read any subsystem under `bench/metrics/`. A `value-metrics` subsystem shows up there automatically; no new chart component.
- `lib/purpose_metrics.py` — reused directly for two of the ten first-set metrics: `MEASURES["github-calls-per-day"]` (`_github_calls`, #1238's own source) and `_stale_relay("leaked")` (#1224, closed). Its `MEASURES`/`PROBES`-as-named-reviewed-code pattern, and `run()`'s per-item try/except isolation, are the pattern the new catalogue's per-metric measure/record loop follows.
- `lib/ticket_stages.py`'s existing stage vocabulary (`claimed`, `rebuilding`, `done`) — local, already-written data that gives first-pass/send-back rate and cycle time with zero new GitHub calls (relevant given #1238, still fresh).
- `lib/main_health.py`'s `STATE` file and `summary` line — already the record of main's test pass/fail, used for the tests-on-main metric instead of a new CI reader.
- `bench/validate_holdout.py`'s `_classify_row` + `HOLDOUT_FIXTURE` — already the route-classifier holdout check (#1212 cites "the route holdout held at 87.5%"); wrapped as a measure function instead of reimplemented.
- `lib/inbox.py` (ADR 0083, #1138) — already the one place "things waiting for MARVIN" land; the hand-off to the publishing loop (#1146, not yet built) is one `inbox.add("public-metrics", …)` call, not new bus machinery. #1146 will consume this pile once it exists.
- `lib/ticket_pipeline.py`'s `_flagged_before`/`_mark_flagged` dedupe-by-URL pattern — reused for making the after-merge trigger idempotent.
- `dashboard/webhook-server/merge.js`'s existing `triggerAfterMerge`/`triggerDiskCleanup` fire-and-forget hook, and `lib/cleanup_sweep.py`'s existing nightly call to `purpose_metrics.run()` — reused as the two trigger points, instead of a new launchd job or webhook.

**Simplest sufficient approach:** one new deep module, `lib/value_metrics.py`, that is a thin catalogue + glue layer over everything above. No new storage format, no new chart component, no new dashboard tab (Vitals doesn't exist yet — see scoping note below), no new cron job.

**Where it spends/saves:** spends nothing new in GitHub calls (reuses local logs for 6 of 10 metrics, delegates the 1 GitHub-touching one to `purpose_metrics`'s existing budgeted caller). Spends a few seconds nightly (holdout check, main-health parse) and a few milliseconds per merge (reading already-written JSON). Saves the alternative — a second measurement bus, a second chart renderer, a second storage format — that would otherwise need maintaining in parallel with `metrics_registry`.

**Capability, not passivity:** this makes MARVIN's own cost/quality claims self-verifying instead of hand-copied (the #1206 bug — a tile undercounting because two code paths computed "the same" number differently — is exactly the failure mode a single catalogue with one source per metric prevents). North star 1 directly (proof that cost falls while quality holds, trended instead of asserted); north star 3 and the career goals indirectly (the portfolio's numbers become provably current once #1146 exists to consume the hand-off).

**Scoping note (not a Decision, an engineering call):** the ticket's "Dashboard" bullet says "a trends view (Vitals, per the tab plan)." Vitals doesn't exist yet in this codebase (no file matches; `docs/agents`/CONTEXT.md describe it as designed, not built — it depends on #1227/#1198 landing first). Building it here would be scope creep onto an unrelated, larger ticket. Instead the trends view lands in the **existing Metrics tab** (`MetricsPage.jsx`), as the `value-metrics` subsystem card that `MetricsScorecard`/`SubsystemDrilldown` already render for any subsystem. When Vitals replaces Metrics (a separate ticket), this view moves with it unchanged, because it was never Metrics-specific code to begin with — it's just a subsystem.

## Decisions

```markdown
## Decisions
<!-- marvin:decisions -->
### evidence-bar: What counts as evidence "holding across a task set" for public-eligibility?
- [ ] A: at least 5 recorded snapshots, spanning at least 7 days, from at least 3 distinct trigger events (recommended)
- [ ] B: at least 10 snapshots spanning at least 14 days
- [ ] C: at least 3 snapshots spanning at least 3 days (looser, faster to go public)

### scope-now: local model tokens/s (#1212) and machine utilisation within ceiling (#1198/#1227) have no shipped source yet — how should this ticket treat them?
- [ ] A: catalogue both now as "not measured" stubs with their intended source and trigger; they start trending automatically once #1212/#1198/#1227 ship, with no further value-metrics work (recommended)
- [ ] B: leave them out of this ticket's catalogue entirely; file a follow-up ticket to add them once their sources ship
- [ ] C: block this ticket until #1212 and #1198/#1227 both land
```

## Tests to write first

Mapped to the ticket's "How we'll try to break it," then the acceptance criteria, then misuse the ticket didn't name. All in `lib/tests/test_value_metrics.py` unless noted; style follows `lib/tests/test_purpose_metrics.py` (fixture `tmp_path`/`monkeypatch`, fake `gh`, no network).

**From "How we'll try to break it":**
1. A noisy metric whose last two points disagree with its longer trend: the direction arrow follows a window of points (e.g. last-K vs previous-K), not the last two — `window_direction()` fixture test, plus a `dashboard/test/` fixture for `MetricChart`'s updated logic.
2. A measure function that raises: `measure_and_record()` writes nothing for that metric this cycle (a gap), never a `0`; a second, unrelated metric in the same run still succeeds (per-metric isolation, mirroring `purpose_metrics.run()`).
3. A metric recorded under a changed method (e.g. a `method_version` bump): the new points form a separate series the chart never silently stitches to the old one's trend/compare baseline.

**From acceptance criteria:**
4. `validate_catalogue()` fails loudly for an entry missing direction, source, trigger, or evidence scope, and passes for the real catalogue.
5. `measure_and_record()` called twice (simulating two merges) appends two snapshots; `metrics_registry.compare()` between them reports the right verdict for both a higher-is-better and a lower-is-better metric (reuses `metrics_registry`'s own tested `compare()`, just confirms the glue calls it right).
6. A single snapshot is never public-eligible; snapshots from only one trigger event (e.g. a backfill script's 5 identical-source points) are never public-eligible; enough distinct, dated snapshots crosses into eligible, per the `evidence-bar` Decision's chosen threshold.
7. Dashboard: the trends view shows every catalogued metric, including not-yet-eligible/private ones (never hidden) — component test on fixture history.

**Misuse the ticket didn't name:**
8. Bad/huge/malformed measured value (NaN, negative where impossible): rejected before `record()`, logged, not stored.
9. Empty history (first ever run): rendered/reported as "not enough data," never 0% or a false green.
10. Each data dependency missing or corrupt: `ticket_stages` dir absent, `main-health.json` missing/malformed, `session_usage` output missing, `gh` unreachable (delegated to `purpose_metrics`, already covered there) — each metric's measure fails to "not measured" and does not take down the run.
11. Repeats/concurrency: the after-merge trigger fires twice for the same PR (double webhook delivery, or two Macs both reacting) — `after_merge(pr_url)` records once, via a `_flagged_before`-style dedupe-by-URL marker (`lib/ticket_pipeline.py`'s pattern).
12. First-pass/send-back rate and cycle time: a ticket with zero `claimed` events in the window, a ticket still open (no `done` event), and a ticket whose stage log is malformed JSON are each excluded, not counted as first-pass by default.
13. Tests-on-main pass rate: a `main-health.json` whose `summary` line doesn't match the expected "`N passed ... M failed`" shape (format drift) reports "not measured," not a wrong number.
14. Tokens/cost per merged PR: a merged ticket with no recorded `cost_usd` (the non-sandbox `run_ticket.py` path, which doesn't set it today) is excluded from the cost average and counted in the evidence scope as "N of M tickets had cost data" — never silently treated as $0.
15. The publishing hand-off: a metric that is *not* public-eligible never reaches `inbox.add()` (no private number leaks toward #1146); a metric that stays eligible across repeated measurements emits the hand-off once per genuine change, not once per measurement (reuses `metrics_registry.compare()`'s own unchanged/noise tolerance to avoid duplicate events).
16. A person's mistake: hand-editing `bench/metrics/value-metrics.<machine>.json` to an invalid shape is read defensively by `index()`/history reads (pre-existing `metrics_registry` behavior — covered by its own tests, not re-tested here, but exercised once to confirm nothing in `value_metrics.py` crashes on top of it).

## Task List

1. `lib/value_metrics.py`: catalogue schema (name, meaning, unit, `direction` of `up`/`down`/`band`(+target range), `source` pointer, `trigger` (`on-merge`/`nightly`), `evidence_scope` descriptor) and `validate_catalogue()`.
2. Pure functions: `window_direction(points, k, higher_is_better)` and `is_public_eligible(history, …)` per the chosen `evidence-bar` Decision threshold.
3. Measure functions reusing existing local data: `_first_pass_rate` / `_send_back_rate` and `_cycle_time_days` from `ticket_stages` (`claimed`/`rebuilding`/`done` events); `_tests_on_main_pass_rate` from `main_health.STATE`'s `summary`; `_tokens_and_cost_per_merged_pr` from `session_usage.aggregate()["by_ticket"]` + `ticket_stages`' `cost_usd`; `_route_holdout_accuracy` from `bench/validate_holdout.py`'s `_classify_row`/`HOLDOUT_FIXTURE`.
4. Delegating wrappers (no new logic): `github-calls-per-day` → `purpose_metrics.MEASURES["github-calls-per-day"]`; `stale-claims-leaked` → `purpose_metrics._stale_relay("leaked")`.
5. Stub entries per the `scope-now` Decision for `local-model-tokens-per-s` (#1212) and `machine-utilisation-within-ceiling` (#1198/#1227): declared in the catalogue, measure raises a clear "source not shipped yet," caught by step 6 as a gap.
6. `measure_and_record(name, now=None)`: runs one entry's measure, validates the value, writes via `metrics_registry.record("value-metrics", …)`; catches and logs per-metric failures as gaps, never crashes the run.
7. `after_merge(pr_url)`: dedupe-by-`pr_url` marker (reusing the `_flagged_before`/`_mark_flagged` shape), runs every `on-merge` metric, then checks eligibility/change and calls `inbox.add("public-metrics", …)` once per genuine eligible change.
8. `run_nightly()`: runs every `nightly` metric.
9. CLI matching `purpose_metrics.py`'s shape: `value_metrics.py catalogue|measure <name>|after-merge --pr-url <url>|nightly`.
10. Wire the merge hook: thread `prUrl` through `redispatch(prUrl)` → `triggerAfterMerge(prUrl, spawnFn)` → new `triggerValueMetrics(prUrl, spawnFn)` in `dashboard/webhook-server/merge.js`.
11. Wire the nightly hook: add `value_metrics.run_nightly()` beside the existing `purpose_metrics.run()` call in `lib/cleanup_sweep.py`.
12. Dashboard fix: change `SubsystemDrilldown.jsx`'s `MetricChart` trend-direction to a windowed comparison (last-K vs previous-K, default K=5) instead of first-vs-last-ever, and render a gap/"not measured" break instead of connecting through a missing point.
13. Confirm the `value-metrics` subsystem card's display label reads "Value metrics" (not the raw key) in `MetricsScorecard.jsx` — smallest viable change, likely a one-line label map.
14. Write all tests from the list above first (`lib/tests/test_value_metrics.py`, plus a small `dashboard/test/` fixture for the windowed-trend chart fix).
15. Small CONTEXT.md glossary addition for "value metric," "evidence bar," and the chosen threshold, once the Decisions are answered.
16. PR: "Closes #1241"; note it's partially blocked by #1146 (hand-off has nothing to consume yet), #1198/#1227/#1212 (two catalogue entries stay "not measured" until they ship).