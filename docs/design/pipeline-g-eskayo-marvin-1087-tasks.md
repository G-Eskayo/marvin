# Implementation Checklist

## Core Module Implementation

- [x] 1. `lib/model_usage.py`: `canonical_model(model_id) -> str`
  - Pure function grouping renamed model IDs into families
  - Test #3: `test_canonical_model_groups_renamed_ids`

- [x] 2. `usage_by_model(rows, days=30, end=None) -> dict`
  - Aggregates session_usage rows (day×kind×model) over a window
  - Share = model's output / kind's total output
  - Tests #4, #5, #8, #9, #13

- [x] 3. `quality_for_kind(kind, independence_report=None) -> dict`
  - Thin adapter over independence.report(kind)
  - Returns "not measured" when baseline != "ok"
  - Limitation: kind-level only, no per-model quality
  - Test #7

- [x] 4. `join(usage, quality, min_sample) -> list[dict]`
  - One cell per (kind, model): usage, sample size, quality
  - Tests #1, #2, #12

- [x] 5. `candidate_moves(cells, min_sample) -> list`
  - Pure function: flags cheaper models where quality holds
  - Currently returns [] (no model-attributed quality yet)
  - Ready for #875 adapters
  - Tests #2, #11

- [x] 6. `report(days=30, min_sample=20, usage_report=None) -> dict`
  - Main function tying everything together
  - CLI: `model_usage.py report [--days 30] [--min-sample 20] [--text]`
  - Tests #6, #10

## Tests

- [x] Create `lib/tests/test_model_usage.py`
  - 14 comprehensive tests covering all test cases
  - Synthetic data for edge cases

- [x] Test #7 Regression: Independence baseline="no_baseline" → "not measured"

- [x] Test #14: New purpose_metrics measure registered

## Purpose Metrics

- [x] 7. Register `"unmoved-candidate-model-share"` in `lib/purpose_metrics.MEASURES`
  - Reads model_usage.report()'s candidate moves
  - Raises ValueError when no candidates exist (unknown, not 0.0): the daily check reports it as "not measured"

## Mock-ups

- [x] 8a. Option A: Per-Kind Overview Cards
  - `docs/design/pipeline-g-eskayo-marvin-1087/a/index.html`

- [x] 8b. Option B: Unified Table View
  - `docs/design/pipeline-g-eskayo-marvin-1087/b/index.html`

- [x] 8c. Option C: Cost-Focused Matrix
  - `docs/design/pipeline-g-eskayo-marvin-1087/c/index.html`

## Documentation

- [x] 9. Design document with Decisions section
  - Three layout options clearly described
  - Marked with `<!-- marvin:mockup -->` tags

## Ready for PR

- [x] Code complete and tested
- [x] Mock-ups created with real data format
- [x] Design decisions documented
- [x] New measure registered for purpose metric
- [x] Ready for draft PR pending decision