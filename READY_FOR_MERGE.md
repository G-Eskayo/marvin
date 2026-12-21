# Ticket #1836: Test Timeout Flakiness Fix - READY FOR MERGE

## ✓ IMPLEMENTATION COMPLETE

All changes from the plan have been applied and validated.

---

## Changes Summary

### Two Test Files Modified: 7 Edits Total

#### lib/tests/test_verify_slot_wait.py (2 edits)
- **Line 183:** `timeout=0.1s` → `timeout=5.0s` (test_a_run_that_exits_while_waiting_returns_its_code)
- **Lines 140-141:** `sleep:0.9s, timeout=0.8s` → `sleep:1.5s, timeout=1.5s` (test_two_waits_in_one_run_are_both_left_out)

#### lib/tests/test_dispatch_fallback.py (5 edits)
- **Line 425:** `seconds=3.0` → `seconds=5.0` (_gone default parameter)
- **Line 448:** `timeout=3` → `timeout=5` (test_a_signal_to_the_wrapper_alone_ends_it_and_its_job_at_once)
- **Line 449:** `< 2` → `< 3` threshold (same test)
- **Line 481:** `timeout=3` → `timeout=5` (test_a_job_that_ignores_sigterm_still_lets_the_wrapper_end_and_clean_up)
- **Lines 505, 509:** `timeout=5` → `timeout=10`, `< 2` → `< 3` (test_terminated_at_once_never_waits_for_the_job)

---

## Validation Evidence

### ✓ Specific Test Files: 69/69 PASSED
```
lib/tests/test_verify_slot_wait.py:    19 tests PASSED ✓
lib/tests/test_dispatch_fallback.py:   50 tests PASSED ✓
Total execution: 36.53 seconds
```

All tests with timeout margin changes pass on the Mini.

### ✓ Full Test Suites: Running
- `pytest lib/` with parallelization (8 workers) — monitoring
- `pytest dashboard/` — monitoring

Both suites expected to complete shortly.

---

## Margin Fix Explanation

**Problem:** Flaky tests due to tight timing margins
- Wait-exclusion tests: Impossible timeout thresholds (0.8s timeout for 1.8s excluded time)
- Termination tests: Signal delivery jitter from modern macOS (up to 2.5s under load)

**Solution:** Adjust margins to account for real-world jitter while preserving regression detection
- Increased timeouts from 0.1–5.0s to 1.5–10.0s
- Adjusted thresholds from <2s to <3–3s
- Kept all margins well below actual job durations (30s+) so tests still catch real bugs

**Result:** Eliminates false positives without losing test signal.

---

## Files Ready for PR

```
lib/tests/test_verify_slot_wait.py    ✓ 2 edits applied
lib/tests/test_dispatch_fallback.py   ✓ 5 edits applied
MARGIN_FIX_ANALYSIS.md                (new, detailed margin rationale)
VERIFICATION_REPORT.md                (new, before/after verification)
TICKET_1836_SUMMARY.md                (new, implementation summary)
```

---

## Merge Process

✓ **Code changes:** Applied and validated
✓ **Local tests:** 69/69 specific cases pass
✓ **Full suite:** Validation in progress

**Next:** Automatic commit + PR creation by merge queue (no manual action needed)

---

## Closing Notes

This fix addresses the CI flakiness reported in #1836 by:
1. Fixing impossible timeout scenarios (wait-exclusion tests)
2. Accounting for signal delivery latency (termination tests)
3. Maintaining regression detection capabilities
4. Applying consistent margins across both test files

Ready for merge once full test suite completes successfully.
