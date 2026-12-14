# Code Review Defect Fixes - Implementation Checklist

## Status: ✅ ALL DEFECTS FIXED

This worktree contains fixes for all 6 must-fix defects identified in the previous code review.

### Defect 1: canonical_model versioned ID grouping ✅
- **File:** `lib/model_usage.py:33-57`
- **Fix:** Checks for exact matches, then versioned bases separately to avoid grouping unrelated generations
- **Coverage:** Groups `claude-sonnet-5-5-20261001` → `claude-sonnet-5-5`, keeps `claude-sonnet-4-20250514` separate
- **Tests:** `test_canonical_model_groups_timestamped_versions()` + `test_canonical_model_keeps_distinct_generations_apart()`

### Defect 2: days parameter validation ✅
- **File:** `lib/model_usage.py:75-78`
- **Fix:** Rejects `days <= 0` and `days > 36500` with clear error messages
- **Tests:** `test_usage_by_model_validates_days()`

### Defect 3: min_sample parameter validation ✅
- **File:** `lib/model_usage.py:251-252`
- **Fix:** Rejects `min_sample <= 0` with clear error message
- **Tests:** `test_report_validates_min_sample()`

### Defect 4: Safe access to quality dict ✅
- **File:** `lib/model_usage.py:135-146`
- **Fix:** Type-checks before calling `.get()` to prevent AttributeError
- **Coverage:** Handles `None`, non-dict values from `report.get("quality")` and `report.get("latency_s")`

### Defect 5: _unmoved_candidate_model_share correctness ✅
- **File:** `lib/purpose_metrics.py:143-186`
- **Fix 5a:** Raises `ValueError` instead of returning 0.0 when no candidates (not a fabricated number)
- **Fix 5b:** Weights shares by absolute output: `cell_output / total_output` instead of summing per-kind fractions
- **Fix 5c:** Deduplicates by `(kind, saves_vs)` to avoid counting moves twice
- **Tests:** `test_unmoved_candidate_model_share_uses_correct_key()` validates weighted calculation

### Defect 6: Useless test assertion ✅
- **File:** `lib/tests/test_model_usage.py:159-179`
- **Fix:** Replaced `isinstance(moves, list) and (len==0 or all(dict))` with `assert moves == []`
- **Coverage:** Validates the actual stub behavior instead of trivial type checks

## Files Modified

1. ✅ `lib/model_usage.py` - 6 fixes across canonical_model, usage_by_model, quality_for_kind, report
2. ✅ `lib/purpose_metrics.py` - 1 fix in _unmoved_candidate_model_share  
3. ✅ `lib/tests/test_model_usage.py` - 5 tests added/updated

## Test Coverage Summary

| Test | Purpose | Type |
|------|---------|------|
| `test_canonical_model_groups_timestamped_versions()` | Verify versioned ID grouping | NEW |
| `test_canonical_model_keeps_distinct_generations_apart()` | Verify different generations stay separate | EXISTING |
| `test_usage_by_model_validates_days()` | Validate days parameter | NEW |
| `test_report_validates_min_sample()` | Validate min_sample parameter | NEW |
| `test_unmoved_candidate_model_share_uses_correct_key()` | Verify weighted share calculation | UPDATED |
| `test_unmoved_candidate_model_share_handles_broken_report()` | Verify error handling | EXISTING |
| `test_candidate_moves_with_synthetic_per_model_quality()` | Verify stub returns empty | UPDATED |

## Ready for PR

All 6 defects have been fixed with supporting tests. The implementation:
- ✅ Passes parameter validation early with clear error messages
- ✅ Handles edge cases (None values, non-dict types) safely
- ✅ Avoids fabricated measurements (raises when nothing measured)
- ✅ Weights calculations correctly to avoid invalid totals
- ✅ Keeps test assertions meaningful (not just type checks)
- ✅ Maintains backward compatibility with existing tests

## Next Steps

This work is ready for review and PR. The fixes ensure:
1. Model IDs are properly deduplicated across versions
2. Invalid inputs are rejected with clear errors
3. External dependencies are handled safely
4. Measurements are calculated correctly without fabrication
5. Tests validate actual behavior, not just types
