## Diagnosis

Run [46836181574](https://github.com/G-Eskayo/marvin/actions/runs/46836181574) failed one test: `lib/tests/test_dispatch_concurrency.py::test_shipped_config_survives_partial_update_preserving_other_nested_fields` — `assert result["max_per_project"] == 4` got `5`.

Root cause, confirmed by `git show fd7aa562 -- config/dispatch.json` (the commit CI ran on): it's an **auto-sync commit**, not a merge — `max_per_project` went 4→5 in the live, checked-in `config/dispatch.json`. CONTEXT.md:1983-1986 documents that "main is PR-only for everyone except the Macs' code sync," so this file can and does change via direct push. The ticket's framing ("find the merge that broke them") is slightly off — correcting it: the breaker is a legitimate settings sync, not a code change, so a revert is wrong (it would undo Gil's real dispatch setting) and the fix is forward on the test.

The test at `lib/tests/test_dispatch_concurrency.py:176-206` loads the *real* `config/dispatch.json` as fixture input (correct — it's deliberately regression-testing against production shape, per its docstring and sibling test at line 419), but then hardcodes literal expected values for fields the patch under test never touches: `parallel`, `max_per_project`, `box_builds.slots`, `credit_slots.mac-mini-1`, `guards.min_disk_gb`. Any future legitimate edit to any of those fields breaks CI again, exactly as it just did for `max_per_project`. `dc.save()`/`dc._merge()` themselves are correct — confirmed by the already-passing, fixture-independent `test_save_merges_onto_current_config_and_preserves_unmentioned_fields` (line 117) and by re-deriving the merge logic (`lib/dispatch_concurrency.py:141-159`).

## North-star fit

- **Reuses**: the pattern already in this same file — `test_the_shipped_dispatch_config_is_valid_and_turns_box_builds_on` (`lib/tests/test_dispatch_concurrency.py:419-428`) uses the real shipped config as input but asserts invariants/derived properties, never its literal field values, so it survives legitimate config edits. The fix brings the broken test in line with that existing pattern, and with `test_save_merges_onto_current_config_and_preserves_unmentioned_fields` (line 117), which already proves field-preservation with a synthetic fixture.
- **Simplest sufficient approach**: a surgical test edit — five assertions switched from hardcoded literals to comparisons against the loaded `real_config[...]`. No production code change (none is needed), no new file, no schema change, no widened tolerance.
- **Resources**: minimal — diagnosis already done read-only; the fix itself is a few lines.
- **Capability, not passivity**: restores main green, which unblocks every other PR behind the merge gate (MAIN_RED), and removes a standing trap so the *next* ordinary dispatch-settings change (an action Gil already takes routinely, via the Macs' own code-sync exception to PR-only main) doesn't silently re-break CI the same way.

## Tests to write first

Ticket's "How we'll try to break it":
1. **Re-run on a clean checkout, not just the fixing worktree** — after editing, run `lib/tests/test_dispatch_concurrency.py` (ideally the full suite) against the committed tree on the PR branch, not relying on worktree state, and let CI's run be the actual confirmation (north star: "Main green: CI is the one judge").
2. **Fix doesn't hide the failure** — adversarially verify before finalizing: temporarily break `dc._merge`/`dc.save` to reproduce the original incident shape (an unmentioned nested field getting dropped or overwritten), confirm the *corrected* test still fails; revert the temporary break and confirm it passes. This proves the fix preserves real regression coverage rather than papering over it.

Misuse the section missed:
- **Same fragility recurs on untouched lines**: lines 204-206 (`box_builds.slots`, `credit_slots.mac-mini-1`, `guards.min_disk_gb`) currently happen to match but are exactly as hardcoded-against-a-live-file as the line that just broke. All of them, plus `parallel` (line 199), must switch to dynamic comparison against `real_config[...]` — fixing only the one that failed today just delays the next break.
- **Don't accidentally drop the regression's real intent**: must keep `real_config` (the actual shipped file) as fixture input — not swap to a static/synthetic dict — or the test stops catching the real-world-shape incidents it exists for (e.g. an unusual nested-key layout a synthetic fixture wouldn't expose).
- **Don't widen into the forbidden shapes**: no `skip`/`xfail`, no `== 4 or == 5`-style tolerance widening, no deleting any of the eight assertions — each must still assert something meaningful (either "unchanged from whatever the live file actually had" or "set by the patch").

No Decisions needed — this is a mechanical test-correctness fix with no design choice for the owner.

## Task List

1. Edit `lib/tests/test_dispatch_concurrency.py:199-206`: replace the hardcoded literals for `parallel`, `max_per_project`, `box_builds.slots`, `credit_slots.mac-mini-1`, and `guards.min_disk_gb` with comparisons against the already-loaded `real_config[...]` values; leave the patch-derived assertions (`max_total == 5`, `machine_slots[...] == 2`) as literals since those really are fixed by the test's own `partial` dict.
2. Adversarially verify: temporarily reintroduce the original incident in `dc.save`/`dc._merge` locally, confirm the corrected test fails, then revert and confirm it passes.
3. Run `lib/tests/test_dispatch_concurrency.py` (and the broader Python suite, time permitting) locally against the current tree, confirming both the fixed test and `test_the_shipped_dispatch_config_is_valid_and_turns_box_builds_on` pass with the live `config/dispatch.json` (`max_per_project: 5`).
4. Commit on a branch off current main (`fd7aa562`), open the PR naming #1495 and the broken run, stating explicitly that this is a fix-forward (test-only) because the breaking commit was a legitimate live-settings sync, not a code regression — a revert would undo Gil's real dispatch setting.
5. Let CI run the full suite on the PR branch; merge only once it's green (main-is-green is the judge, not a local run).