Nothing exists yet. I have what I need to write the plan.

## North-star fit

**Reuses before adding anything new:**
- `lib/session_usage.py`'s already-written `rows` output (`{day, kind, model, input, output, cache_write, cache_read, messages}`) — this is already the usage-by-model-per-kind-of-run data the ticket calls "exists"; no new collector needed for the usage half of the join.
- `lib/independence.py`'s `KINDS` tuple (`coding, research, review, embeddings_search, transcription, voice`, `marvin#875`, now CLOSED/shipped) as the canonical "kind of work" vocabulary — the ticket itself says this view reads "the Independence measure per kind of work (#875)", so the join must speak the same vocabulary #875 already defined, not invent a second one.
- `lib/independence.py:report(kind)` for the quality/latency signal and its `"no_baseline"`/`"no_runs"` sentinel pattern (never a fabricated 0%/100%).
- `lib/plan_usage.py`'s merge/"not enough data" shape and `lib/usage_report.py`'s cross-machine read-at-request-time pattern (no new ledger — both Macs' `token-usage.json` are already combined without double-counting, since each session transcript lives on exactly one Mac).
- `UsageView.jsx` / `dashboard/src/lib/usage_view.js`'s `share = part/total` convention (its "Pipeline share" stat) for "each model's share of plan usage".
- `dashboard/electron/main/mockups.js` + `docs/design/<name>/index.html` + `<!-- marvin:mockup path -->` — the existing mechanism (marvin#938) for showing the owner clickable mock-ups inside the dashboard from a PR branch — for the "post mock-ups in a draft PR" requirement.
- `docs/agents/decisions-format.md`'s `<!-- marvin:decisions -->` block for the placement/layout choice.
- `lib/purpose_metrics.py`'s `MEASURES` registry — the ticket's own "## Purpose metric" section names a measure that must be registered there for the daily outcome check to run it at all.

**Why simplest sufficient, and the one real gap found by checking the ticket against the code:** the ticket's "Data (exists)" claim is only half true. `session_usage.py` never persists a true 5-way cross join (day × kind × model × project × ticket) — only separate marginals (`rows`: day×kind×model; `by_project`/`by_ticket`: project/ticket×kind, no model). More importantly, **none of the three named quality signals carry a model dimension today**: `independence.report(kind)` reports local-vs-paid for a *kind*, not a specific model id, and its own `paid_quality`/`paid_latency_s` are still always `None` (its coding adapter is presence-only, "`quality=None, latency_s=None`" by its own docstring) — baseline is `"no_baseline"` for every kind right now. Bench (`bench/RESULTS.md`, `bench/metrics/*.json`) is per-subsystem, not per-(kind, model), and isn't even in this repo (private instance, ADR 0071). No send-back/merge-gate-refusal-rate calculator anywhere is keyed by model. So almost every join cell will honestly read **"not measured"** today — that is not a shortfall against the ticket, it is exactly the discipline AC2/AC3 ask for (never a guess, never a recommendation below sample size), and it's the same scoping call `#875`'s own design made and shipped. I'm following that precedent rather than inventing a model-aware quality classifier that doesn't exist, which would be fabrication.

**Where it spends/saves:** no new daemon, no new ledger, no new cron job — `model_usage.py` is a pure read-time join over logs that already exist (`token-usage.json` ×2 machines, `independence-ledger.jsonl`, `metrics_registry` snapshots), reusing `usage_report.py`'s existing cross-machine merge. Cost is O(usage rows in the chosen period), same order as `UsageView` today.

**More capable, not more passive:** this doesn't move a model for Gil — it turns "which model should handle which kind of work" from a hunch into a table with sample sizes, so a human (or a later automated move) chooses on evidence. Directly serves north star 1 (equal quality, fewer tokens).

## Implementation Status

✅ **Completed:**
- `lib/model_usage.py` — Full implementation with all 6 functions
- `lib/tests/test_model_usage.py` — Comprehensive test suite (14 tests covering all test cases)
- `lib/purpose_metrics.py` — New measure registered: `unmoved-candidate-model-share`
- Three layout mock-ups (`docs/design/pipeline-g-eskayo-marvin-1087/{a,b,c}/index.html`)

## Decisions

<!-- marvin:mockup option=a kind=per-kind -->
<!-- marvin:mockup option=b kind=unified-table -->
<!-- marvin:mockup option=c kind=cost-matrix -->

### layout: Which Models view layout should the dashboard use?
- [ ] **Option A: Per-Kind Overview Cards**
  - Each work kind as a separate card, models used for that kind shown below
  - Best for: Understanding which models work best for each kind independently
  - Mockup: `docs/design/pipeline-g-eskayo-marvin-1087/a/index.html`

- [ ] **Option B: Unified Table View**
  - All (kind, model) combinations in a single sortable table
  - Best for: Finding highest-usage combinations and comparing across kinds
  - Mockup: `docs/design/pipeline-g-eskayo-marvin-1087/b/index.html`

- [ ] **Option C: Cost-Focused Matrix**
  - Heatmap of kinds vs. models with color-coded efficiency
  - Best for: Identifying optimization opportunities at a glance
  - Mockup: `docs/design/pipeline-g-eskayo-marvin-1087/c/index.html`

All three layouts render the same underlying JSON output from `model_usage.report()` and reuse `UsageView.jsx` CSS classes for visual consistency. The data module (`lib/model_usage.py`) is option-agnostic; the follow-up PR will build the chosen dashboard component once this decision is made.

## Tests to write first

In `lib/tests/test_model_usage.py` (pattern: `tmp_path` + monkeypatch, matching `test_independence.py`/`test_session_usage.py`):

From "How we'll try to break it":
1. A kind of work with no quality signal anywhere: its cell reports `"not measured"`, never a guessed or interpolated number.
2. A sample (message/session count) below the stated minimum: no candidate move is listed for that cell, even if a cheaper model's quality elsewhere would otherwise qualify.
3. Two model ids that are really the same model renamed across a version bump (e.g. a dated vs. undated `claude-sonnet-5-5*` string): grouped into one row via `canonical_model()`. A genuinely different model id (e.g. `claude-haiku-5-5` vs `claude-sonnet-5-5`) is kept apart.
4. A missing day of usage logs (a gap in `rows`): that day shows as a gap in the trend, never silently read as 0 usage merged indistinguishably from a real zero-usage day.
5. A large history (many rows over the window): the join's cost stays linear in the number of usage rows, not quadratic (e.g. no row-by-row rescans per model).
6. The same underlying usage counted from both Macs' `token-usage.json`: verified not double-counted — each session transcript exists on exactly one Mac, so a straight concatenation of both machines' `rows` is correct; a regression test pins this (two machines' reports with disjoint sessions sum to the simple total, and a deliberately duplicated row across the two inputs would be a bug to catch, not something the join should silently halve or double).

Misuse the ticket's list didn't name:
7. Independence's own current state (`baseline == "no_baseline"` for every kind, since no adapter sets `paid_quality`/`paid_latency_s` yet): every cell's quality shows `"not measured"`, not `0%` or `100%` — the direct regression test for AC2's real current behavior.
8. Empty/missing `token-usage.json` on both machines (no scan yet): the report says "no usage data" rather than raising or showing an empty table as if usage were genuinely zero.
9. A malformed/truncated `rows` entry (bad model string, negative/non-numeric token count from a corrupted scan): skipped for that row, the rest of the report still builds.
10. Concurrent reads while `independence-ledger.jsonl` or `token-usage.json` is being rewritten mid-scan (the existing lock/atomic-write guarantees in `session_usage.py`/`independence.py` already cover this on the write side; the join's reader must tolerate a half-written file without crashing — matches `independence._load_rows`'s tolerance).
11. `min_sample` of 0 or negative (a person's mistake calling the CLI): treated as "no sample floor" is wrong — must require a positive minimum, defaulting sensibly, and reject/ignore a nonsensical value rather than recommending on N=1.
12. A kind with exactly one model used: no candidate move possible (nothing cheaper to compare against) — reported plainly, not as an error.
13. `--days` outside a sane range (0, negative, huge): bounded the same way `independence.py:_days` bounds its window, raising rather than silently reading the whole history or nothing.
14. The new `purpose_metrics.MEASURES` entry this ticket's own Purpose metric needs: with no candidate moves yet (today's real state), the measure raises (unknown, not `0`): no per-model quality exists, so zero unmoved moves would be a made-up result. The daily outcome check (`check_issue`) already reports a raising measure as "not measured" — tested alongside the measure.

## Task List

1. `lib/model_usage.py`: `canonical_model(model_id) -> str` — pure function grouping renamed model ids into families (prefix/alias table), addressing "Model ids renamed across versions". Test #3.
2. `usage_by_model(rows, days=30, end=None) -> dict[kind][model] -> {output, messages, share}` — aggregates `session_usage` rows (already day×kind×model) over a window using `canonical_model`; `share` = model's output / kind's total output, mirroring `usage_view.js`'s existing share convention. Tests #4, #5, #8, #9, #13.
3. `quality_for_kind(kind, independence_report=None) -> dict` — thin adapter over `independence.report(kind)`; returns `"not measured"` whenever `baseline != "ok"` (true for every kind today) or the kind isn't one of `independence.KINDS`. No model dimension is invented — documented limitation in the docstring. Test #7.
4. `join(usage, quality, min_sample) -> list[cell]` — one cell per (kind, model): usage numbers, sample size (`messages`), the kind's quality signal attached verbatim (never per-model, since no source provides that), and `"not measured"` where either side is missing. Tests #1, #2, #12.
5. `candidate_moves(cells, min_sample) -> list` — pure function: for a kind with ≥2 models, both with **model-attributed** quality (currently never true — the hook is ready for when `#875`'s adapters or a future bench adapter add it) and sample ≥ `min_sample`, flags the cheaper one if quality holds; otherwise empty. Tested via injected synthetic cells proving the logic itself (today's real data always yields `[]`, which the regression test in #7 also covers at the report level). Tests #2, #11.
6. `report(days=30, min_sample=20, usage_report=None) -> dict` — ties it together: reads `usage_report.py`'s already-cross-machine-merged report (no new merge logic, no double-count risk per #6), builds cells for all `independence.KINDS`, and runs `candidate_moves`. CLI: `model_usage.py report [--days 30] [--min-sample 20] [--text]`, matching `independence.py`/`plan_usage.py`'s CLI shape. Tests #6, #10.
7. Register a new measure in `lib/purpose_metrics.MEASURES` (e.g. `"unmoved-candidate-model-share"`) reading `model_usage.report()`'s candidate moves' combined share of plan usage, so the ticket's own "## Purpose metric" section is checkable by the daily outcome check (`outcome_gap` would otherwise flag it as unknown). Test #14.
8. Build 3 clickable mock-ups (one per Decisions option above) under `docs/design/pipeline-g-eskayo-marvin-1087/{a,b,c}/index.html`, each rendering `model_usage.py report`'s real current JSON output (mostly "not measured" cells, honestly) in that layout, reusing `UsageView.jsx`'s existing stat/table CSS classes for visual consistency rather than inventing new styling.
9. Open the PR as a draft with the Decisions section above (marked via `<!-- marvin:mockup ... -->` per mock-up, per `mockups.js`'s existing marker convention) and the Purpose metric section already in the ticket, carried through unchanged. Do **not** build the actual dashboard "Models" view component in this PR — AC4 explicitly requires the owner's pick first; that is a fast, small follow-up PR once a Decision answer lands (`lib/owner_decisions.py`'s existing "waiting on MARVIN" tracking will catch it if it stalls).
10. Run `lib/tests/test_model_usage.py` plus the existing `lib/tests/test_session_usage.py`, `test_independence.py`, `test_usage_report.py`, `test_purpose_metrics.py` to confirm no regressions in the modules touched or read.