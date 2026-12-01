## North-star fit

Reuses the existing single point of control: `lib/dispatch_concurrency.py`'s `save()`/`validate()` pair is already "the one validator and the one writer of config/dispatch.json" (per the comment at the top of `dashboard/electron/main/dispatch_concurrency.js`), and the dashboard's `setConcurrency` already just forwards whatever object it's given to `dispatch_concurrency.py set` — confirmed by reading `dashboard/electron/main/dispatch_concurrency.js:31-36` and `dashboard/src/components/ParallelToggle.jsx:53-57` (the latter already spreads `{...s, ...patch}` client-side before calling, so the UI's own saves already send a full object; the real exposure is any direct CLI call with a partial object, which is exactly what the issue describes happening on 2026-12-01). So the fix belongs entirely in `save()`/`validate()` in `lib/dispatch_concurrency.py`; no dashboard-side change is needed.

The root cause: `save()` calls `validate(settings)` directly (`lib/dispatch_concurrency.py:108-112`), and `validate()` always starts its output from `DEFAULTS` (`line 51`), filling in only the keys present in the given object. A partial object is therefore merged against the *defaults*, not against what's actually on disk — so every field the caller didn't name reverts to its default. This matches the incident exactly: `set '{"max_total": 5, "machine_slots": {...}}'` against the real `config/dispatch.json` (`parallel: true, max_per_project: 4, box_builds.slots: 1`) would silently produce `parallel: false, max_per_project: 1, box_builds.slots: 0`.

Simplest sufficient fix: read the current saved file first, normalize it through the existing `validate()` (reusing it, not duplicating its defaulting logic), merge the incoming partial object onto that normalized base (one new small `_merge` helper, nested per-key for `machine_slots`/`credit_slots`/`guards`/`box_builds`), then validate the merged result exactly as today and write only if clean. No new file, no new abstraction beyond one ~15-line helper next to `save()`.

Tokens/resources: no change in cost — same validator, same atomic write, one extra read of the already-tiny settings file per `save()` call (negligible).

Phone-OS direction: N/A, pure correctness fix.

Capability: removes a trap that silently undid dashboard/CLI settings changes without any error — leaves the owner (and any agent following a handoff) able to trust that a targeted change stays targeted, instead of having to re-specify the whole file every time.

One small, closely related hardening I'm folding in rather than filing separately: `validate()` already refuses a malformed `box_builds` (wrong type) with a named problem (`line 77-78`), but `machine_slots`, `credit_slots`, and `guards` silently ignore a wrong type and fall back to defaults with no problem reported (`lines 64, 70, 87-88`, each gated by `isinstance(..., dict)` with no `else`). Under the new merge-based `save()`, naming one of those keys with a bad type (e.g. `set '{"machine_slots": "oops"}'`) would otherwise *look* like "refused" but actually silently wipe that section back to defaults — the exact failure mode this ticket exists to close. I'm adding the same explicit problem message `box_builds` already has, for the other three sections. Same function, same existing pattern, not a new mechanism.

## Tests (written first)

In `lib/tests/test_dispatch_concurrency.py`, next to the existing `--- settings ---` block:

From "How we'll try to break it":
1. `test_set_partial_box_builds_keeps_other_box_fields` — save a full settings dict with a distinct `box_builds` (custom memory_mb/vcpus/timeout_s/reserve_mb), then `save({"box_builds": {"slots": 1}}, path)`; assert memory_mb/vcpus/timeout_s/reserve_mb are unchanged and slots is 1.
2. `test_set_empty_object_is_a_no_op` — save a full custom settings dict, then `save({}, path)`; assert `load(path)` is byte-for-byte the same dict as before.

From the acceptance criteria (general + each named nested section):
3. `test_set_partial_keeps_every_untouched_top_level_field` — save a full custom dict, then a partial `{"max_total": N}`; assert every other top-level field (`parallel`, `max_per_project`, `machine_slots`, `credit_slots`, `guards`, `box_builds`) is untouched.
4. `test_set_partial_machine_slots_merges_per_key` — save `machine_slots: {"mac-mini-1": 2, "macbook-pro-1": 2}`, then set only `{"machine_slots": {"mac-mini-1": 4}}`; assert `macbook-pro-1` stays 2.
5. `test_set_partial_credit_slots_merges_per_key` — same shape for `credit_slots`.
6. `test_set_partial_guards_merges_per_key` — save custom `guards`, set only `{"guards": {"min_disk_gb": 5}}`; assert `min_github_budget_pct` survives.
7. `test_set_invalid_field_still_refused_and_nothing_saved` (regression of the existing test, re-asserted against a *pre-populated* file this time, not an empty one) — save a full valid dict, then attempt a partial `{"max_total": 0}`; assert `ValueError` and that `load(path)` afterward is still the original, unmodified dict (not just "file didn't exist").

Misuse the ticket's list didn't spell out, required by `docs/north-stars.md` guiding principles ("tests try to break it"):
8. `test_set_non_dict_top_level_is_refused_not_silently_accepted` — save a full dict, then `save([1, 2, 3], path)` and `save("oops", path)`; assert both raise `ValueError` and the saved file is untouched. (Covers the pre-fix latent variant: `validate()` treats any non-dict `raw` as `{}`, which — combined with a naive merge — would otherwise reset everything to defaults with no error.)
9. `test_set_nested_section_wrong_type_is_refused_not_silently_defaulted` — for each of `machine_slots`, `credit_slots`, `guards` (parallels the existing `box_builds` type check): save a full custom dict, then `save({"machine_slots": "nonsense"}, path)`; assert `ValueError` naming the field and the file unchanged. (Closes the gap described above.)
10. `test_set_explicit_null_for_a_named_field_does_not_wipe_it` — save a full dict, then `save({"box_builds": None}, path)`; assert `box_builds` is unchanged (an explicit `null` for a field "names" nothing useful, so it must not reset to defaults the way a careless `JSON.stringify(undefined-stripped-object)` could produce).
11. `test_set_against_missing_file_still_works` (regression, already implicitly covered by `test_save_then_load_round_trips`, keep as-is) — first-ever save with no existing file falls back to `DEFAULTS` as the merge base.
12. `test_set_against_corrupted_existing_file_merges_from_defaults` — write unparseable JSON to the target path, then `save({"max_total": 3}, path)`; assert it succeeds (base falls back to `DEFAULTS`, same as `load()`'s existing tolerance) rather than raising on the corrupt read.
13. `test_sequential_partial_sets_each_keep_the_others_change` (repeats) — `save({"max_total": 3}, path)` then `save({"max_per_project": 2}, path)`; assert the final file has both `max_total == 3` and `max_per_project == 2` (neither call undoes the other).
14. `test_cli_set_partial_merges_against_the_saved_file` — CLI-level version of #3, through `_cli(["set", ...])` with `dc.PATH` monkeypatched, mirroring the existing `test_cli_get_prints_settings_and_set_refuses_invalid` style.

No dashboard/JS tests need to change — `dashboard/test/dispatch_concurrency.test.js` already mocks the Python `run` call, so it doesn't exercise merge semantics and doesn't need new cases (the dashboard just forwards whatever the UI gives it, and the UI already sends full objects).

No Decisions section — nothing here needs the owner to choose; the merge semantics, the non-dict refusal, and the nested-type refusal are all dictated directly by the ticket's acceptance criteria and the stated north star ("a settings change touches only what it names").

## Task List

1. Add `_NESTED_SECTIONS = ("machine_slots", "credit_slots", "guards", "box_builds")` and a `_merge(base: dict, patch) -> dict` helper in `lib/dispatch_concurrency.py` (near `save()`): non-dict `patch` → no-op copy of `base`; `None` values (top-level or within a nested dict) are skipped, never overwrite; a nested-section key merges per-key only when the patch value is itself a dict, otherwise passes the raw value through for `validate()` to catch.
2. Rewrite `save()` to: read the current file (falling back to `{}`/`DEFAULTS` on missing/unreadable/non-dict, same tolerance as `load()`), normalize it through `validate()` to get a full valid base, reject a non-dict `settings` argument with `ValueError("settings must be an object")`, merge `settings` onto that base via `_merge`, then `validate()` the merged result and write/raise exactly as today.
3. Add explicit type-check problems for `machine_slots`, `credit_slots`, and `guards` in `validate()`, mirroring the existing `box_builds` check (`"<field> must be an object"` when present, non-null, and not a dict).
4. Update the module docstring (`lib/dispatch_concurrency.py:1-10`) and `save()`'s/`_cli`'s docstrings (`lines 108-109`, `386-389`) to describe merge-on-set instead of replace-on-set.
5. Write all 14 tests above in `lib/tests/test_dispatch_concurrency.py`, run them, confirm they fail against the current code and pass after steps 1-3.
6. Run the full Python test suite for this file (`pytest lib/tests/test_dispatch_concurrency.py`) and confirm `test_the_shipped_dispatch_config_is_valid_and_turns_box_builds_on` and all pre-existing tests still pass unchanged.
7. Re-check `config/dispatch.json`'s current real content against the fix: simulate the exact incident call (`save({"max_total": 5, "machine_slots": {...}}, "config/dispatch.json")`-shaped partial against a copy of the real file) to confirm `parallel`, `max_per_project`, and `box_builds.slots` now survive — add this as a regression test using the real shipped file as fixture input, not just synthetic data.