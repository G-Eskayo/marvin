1. `.github/workflows/ci.yml`: add `actions: write` to `main-red`'s `permissions`; pass `--attempt "$GITHUB_RUN_ATTEMPT" --run-id "$GITHUB_RUN_ID"` to the report step.
2. `lib/main_red.py`: thread `attempt`/`run_id` through `report()`/`main()`; on attempt 1 + red, call `gh run rerun <run_id> --failed` instead of filing a ticket (swallow a non-zero exit).
3. `lib/main_red.py`: on attempt ≥ 2 + red/green, keep today's exact red-ticket path; on green, add the per-test "Flaky: `<test>`" file-or-comment path (new `file_flaky()`/`_attempt1_failing_tests()` functions), reusing `_ensure_label`/`_mentions`-style dedupe.
4. `lib/main_red.py`: on attempt ≥ 2 + unknown (cancelled/skipped), add the main-head staleness check and the "no runner → red" override.
5. `lib/tests/test_main_red.py`: write tests 1–13 above against the extended `FakeGh`.
6. `dashboard/webhook-server/merge_facts.js`: add the per-head "saw failing" tracking in `createQueueLoader`, threading `rerunning` into `mainStateFrom`.
7. `dashboard/webhook-server/merge_order.js`: add `rerunning` to `mainStateFrom`'s signature/return and to the pending reason text.
8. `dashboard/test/merge_queue_main_state.test.js` (+ a `merge_facts` test file if the loader tests don't fit there): write tests 14–17.
9. Run the full Python + dashboard suites locally before opening the PR (per "Full suites before a hand-merge" — this changes CI's own gate logic, so a broken main here is especially expensive).