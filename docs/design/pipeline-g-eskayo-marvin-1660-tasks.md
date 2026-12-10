1. `lib/load_generator.py` + `lib/tests/test_load_generator.py`: CLI (`run --workers N`), process-group spawn/kill, per-child `--max-seconds` safety cap.
2. `dashboard/webhook-server/failure.js`: factor out `failingTestNames()`; add `GATE_FLAKY_PR_TEST` branch + `STRESS_FLAKY_HEADER` marker to `summarizeGateFailure`.
3. `dashboard/webhook-server/stress_test.js` (new): `changedTestFiles()`, `stressChangedTests()`, constants, default load-generator wiring (spawn/kill `lib/load_generator.py`).
4. `dashboard/test/stress_test.test.js` (new): tests 1, 2, 3 (partial), 6-13 above, using real git fixtures in the `gate_flaky_rerun.test.js` style plus fake `exec`/`holdSlot`/`loadGen`.
5. `dashboard/webhook-server/merge.js`: add `stress` param to `rebaseAndRetest`; insert the stress call before the push; wire both `rebaseAndRetestFn` call sites (marvin-only gets it, `ctx` branch doesn't); extend the `!gate` skip loop; extend the gate-passed stage detail for `result.stressed`.
6. `dashboard/webhook-server/stress_test.js`/`merge.js` tests for 4, 5, 14 (timeout/budget enforcement, progress-event emission, abort-safety) — extend `dashboard/test/gate_flaky_rerun.test.js` or the new test file with `rebaseAndRetest`-level cases analogous to its existing ones.
7. `dashboard/src/lib/merge_progress.js`: add `['stress', 'Stress-testing new tests']` to `MERGE_STAGES`.
8. `dashboard/test/merge_progress.test.js`: update the `MERGE_STAGES` label snapshot (line 13) to include the new stage.
9. Full suite run (Python + dashboard) before marking done, per the no-hand-merge-without-full-suites rule.