## North-star fit

**Reuses:** the outbox-ledger pattern from `lib/disk_ledger.py:append_entry` (device+date-keyed JSONL, same-day overwrite, different-day append) for the daily per-kind row; `lib/plan_usage.py`'s shape of `summarize()`/`report()` (merge-across-Macs, explicit "not enough data" sentinel, injected `ssh`/reader for testability) for the cross-machine report and 30-day trend; the content-hash dedup idea from `lib/history_store.py` (`events.hash UNIQUE`) for "two Macs reporting the same run"; `lib/job_events.job_run` for wrapping the daily collection job, the same way `session_usage.refresh` and `history_store.main` do. No new persistence mechanism, no new concurrency primitive, no new cross-machine protocol — all three already exist and are proven in this codebase.

**Simplest sufficient approach:** a single pure-computation module (`lib/independence.py`) that knows nothing about any one source. It consumes normalized "run" records (`kind`, `origin: local|paid`, `quality`, `latency_s`, an `id` for dedup) through a small, explicit adapter interface, and is responsible only for: the bar test (CONTEXT Q5: quality ≥ 95% of the paid median, latency ≤ 1.5× the paid median — a floor/ceiling, not a symmetric band, so *beating* the baseline, the stated stretch goal, is never excluded), the daily ledger write, and the cross-machine 30-day report. Per-kind data collection is a pluggable adapter, so each of the five named sources becomes a small, separately-landable piece rather than one monolithic script — this is also why #1087 explicitly says it reads "the Independence measure per kind of work (#875) **once it exists**": downstream tickets are already written assuming this shape.

**Where it spends/saves:** tiny. Ledger rows are O(runs/day), capped; the report reads at most 30 days × a handful of kinds × 2 Macs. No new daemon — it rides the existing daily-sweep job pattern (`job_catalog.py`).

**More capable, not more passive:** this doesn't automate a decision for Gil — it answers a question MARVIN currently can't answer at all ("which kinds of work can already run without the paid plan, and where do they fall short"), the lever Vitals needs to make that tradeoff visible rather than invisible.

**Checking the ticket's own framing against the code:** the ticket lists five sources as if all were ready to wire today. They aren't equally ready:
- **dispatch records / `builder-billing.jsonl`** (`lib/dispatch_concurrency.py:log_billing`, `lib/builder_auth.sh`): real today, but it's presence-only — `{at, task, mode, why}`, no quality or latency. Every row's `mode` is `"plan"` or `"api"` — both paid; there is no local-coding-run producer anywhere in the code.
- **the bench records kept by #844**: #844 is still open. The bench-record *shape* `metrics_registry.py` reads (`all_latest`) exists and is stable, but the per-run history needed for a 30-day trend isn't exposed by its public API (`latest()` returns only the newest snapshot), and the private-instance files it reads (`bench/metrics/*.json`, ADR 0071) aren't in this repo to verify against.
- **local-model runs**: no per-call log exists anywhere (`model_registry.py` only tracks `last_used`, not quality/latency per invocation) — confirmed by grep, not assumed.
- **the usage report / `session_usage.py`**: its `kind` field is `interactive/subagent/headless` (session shape), not "coding/research/review/…" (work-domain shape, per CONTEXT.md) — mapping one to the other is a real design question that #1087 inherits, not something to invent here.
- **quality for coding** ("the pipeline's send-back rate and tests"): no send-back-rate calculator exists in the code today.

So I'm scoping this ticket to the reusable engine plus **one real, fully-grounded adapter** (coding, via `builder-billing.jsonl`) as the tracer bullet, and leaving the other four kinds correctly reporting **"no runs"** (true today) rather than fabricating data or guessing at #844's eventual format. That's not a shortfall against the AC — AC2 ("no baseline", not 100%) is exactly the discipline that makes an unwired kind safe to ship honestly.

## Decisions

None needed. CONTEXT.md's Q5 (the quality/latency bars) is already decided by Gil; the "within 5%"/"1.5×" wording resolves unambiguously once you note the ticket itself calls *beating* the baseline the stretch goal, which only makes sense if the bar is a floor/ceiling, not a symmetric band. The choice of which single source to wire first is an engineering scoping call, not an owner choice — #844 is a hard blocker (still open) for the bench-records adapter, not a preference.

## Tests to write first

In `lib/tests/test_independence.py` (pattern: `tmp_path` fixtures + monkeypatch, matching `test_disk_ledger.py`/`test_plan_usage.py`):

From the ticket's "How we'll try to break it":
1. A local run whose quality is below 95% of the paid median (or latency above 1.5×): **not** counted in `independent_runs`, even though it's local.
2. A kind with zero runs in the window: reports `"no_runs"`, not a 0% share and not an exception.
3. The same underlying run reported from both Macs (same content-derived `id`, different `device`): counted once in the merged report, not twice.

Misuse the ticket's list didn't name:
4. Paid runs exist but none carry a measured quality/latency (today's real coding case): `baseline == "no_baseline"`, never `100%` and never a numeric share — this is the direct regression test for AC2's actual failure mode.
5. A malformed/truncated line in `builder-billing.jsonl` (bad JSON, half-written last line): skipped, the rest of the file still loads, no crash.
6. A local run with quality present but latency `None` (or vice versa): excluded from `independent_runs` (can't verify the bar on an unmeasured dimension) — not silently treated as passing.
7. Two processes writing today's ledger row for the same device/kind at once (threaded, mirroring `test_disk_ledger.py`'s concurrency test): the file ends up with exactly one well-formed row for that device/day/kind, not a corrupted or duplicated one.
8. Rerunning the daily collector twice on the same day for the same device: idempotent overwrite (one row), not an appended duplicate that would double-count in the 30-day merge.
9. An unwritable/unreadable ledger path (permissions): the collector reports a failure through the job wrapper rather than crashing the caller; a report read against a missing/corrupt ledger file returns `"not enough data"`, matching `plan_usage.load_rows`'s tolerance.
10. A very large `builder-billing.jsonl` / many days of ledger history: the 30-day report only reads the last 30 days' worth of rows (bounded), not the whole file's lifetime.
11. An empty `builder-billing.jsonl` (file exists, zero lines): `paid_runs == 0` for that day, not an error.
12. `meets_bar` pure-function table test: exactly-at-5%-below quality, exactly-at-1.5×-latency, and comfortably-beating-baseline-on-both all resolve the way CONTEXT's Q5 implies (floor/ceiling, never excluding a run for being *better* than baseline).

## Task List

1. `lib/independence.py`: define `KINDS = ("coding", "research", "review", "embeddings_search", "transcription", "voice")` and the bar constants (`QUALITY_FLOOR_RATIO = 0.95`, `LATENCY_CEILING_RATIO = 1.5`).
2. `meets_bar(run_quality, run_latency_s, baseline_quality, baseline_latency_s) -> bool | None`: pure function, floor/ceiling semantics, `None` when either input is unmeasured. Tests #1, #6, #12.
3. Run-record normalization + `id`: a stable content hash (device, source, raw line) per run, reused for dedup, mirroring `history_store._hash`. Test #3.
4. Ledger row read/write: `record_day(device, date, kind, paid_runs, local_runs, paid_quality, paid_latency_s, path=LEDGER_PATH)`, same-day-overwrite/different-day-append + `fcntl` lock, mirroring `disk_ledger.append_entry`/`add_moved_to_cold`. Tests #5, #7, #8, #11.
5. `report(kind, days=30, devices=..., now=None) -> dict`: merges rows across Macs and the window, computes `baseline` (`"ok"` only when paid quality *and* latency samples exist in-window), `share` (sentinel `"no_baseline"`/`"no_runs"` vs. numeric), current quality/latency p50s and their bar status, and the day-by-day trend list. Tests #2, #4, #9, #10.
6. Coding adapter: `collect_coding_runs(path=~/.claude/logs/builder-billing.jsonl, since) -> list[run]` — every line is a paid run, presence-only (`quality=None`, `latency_s=None`); malformed lines skipped. Test #5, #11.
7. Daily CLI entrypoint (`independence.py daily`) wrapped in `job_events.job_run`, writing today's coding row; `independence.py report --kind <k> [--days 30] [--text]` for Vitals/#1087 to consume later, matching `plan_usage.py`'s CLI shape.
8. Add a `job_catalog.py` entry (`"independence-ledger"`) so the new daily job isn't invisible to the waste sweep: `goal: "ns1"`, `reporter: "independence-ledger.jsonl"`, `consumer: "Vitals Independence card (#878), model-usage view (#1087)"`.
9. Run the full test suite above plus the existing `lib/tests/test_dispatch_concurrency.py` and `lib/tests/test_job_catalog.py` to confirm no regressions in the modules touched.