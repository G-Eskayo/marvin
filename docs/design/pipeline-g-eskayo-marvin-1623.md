I have everything needed. Here's the plan.

## North-star fit

**Reuses:** the codebase already has the correct deterministic-corruption pattern — `b[5] ^= 0xFF` in `test_data_corrupted_at_rest_on_the_cold_host_is_caught_and_the_folder_stays_parked` (`lib/tests/test_cold_store.py:275`). This fix ports that exact idiom (bit-complement a byte so it is *guaranteed* to change, not merely written to a fixed value) into the shell fragment used by the two in-transit-corruption tests. It also reuses the established "fix the flaky test, don't touch working production code" precedent from commit `3aa4803b` (#1121, `test_du_runs_at_low_priority`), and the main-red fix-forward design-doc convention already used in #1495, #1347, #1455 (`docs/design/pipeline-g-eskayo-marvin-<N>.md` + `-tasks.md`).

**Root cause (verified, not assumed):** `lib/tests/test_cold_store.py:139-151` (`test_corruption_that_keeps_happening_fails_the_park_and_keeps_the_local_copy`) corrupts the cold-side copy of `big.bin` after every rsync by writing the fixed byte `'X'` (0x58) at offset 1000. `big.bin` is `os.urandom(300_000)` (`lib/tests/test_cold_store.py:43`), freshly randomized on every test run. If the original byte at offset 1000 already happens to equal `0x58` — probability 1/256 ≈ 0.39% per run — the "corruption" is a no-op: the cold copy matches the manifest, `park()`'s `compare()` (`lib/cold_store.py:446-453`) finds no problems, and `park()` returns normally instead of raising `ColdError`. That is exactly the observed failure: `Failed: DID NOT RAISE ColdError`. No commit between the last green run and `4fda1640` touches `lib/cold_store.py` or `lib/tests/test_cold_store.py` (checked via `git log 4e312bae..4fda1640`), and the sibling test at line 126-136 uses the identical fixed-byte pattern but doesn't assert failure, so it never surfaces the bug — it only silently loses coverage on the rare occasion the byte collides. `4fda1640` (the exam-mode merge) is innocent; this is latent flakiness introduced when the test was added in `4e312bae` (#1455, Dec 3), that happened to roll a 1-in-256 coincidence on this CI run. **No revert is needed** — there is nothing to revert; the fix is small and confined to the test file.

**Simplest sufficient approach:** no production code changes. `cold_store.py`'s verify/repair logic is correct. Fix is a few lines in one test file: replace the fixed-byte write with a read-byte, XOR-0xFF, write-back shell fragment, factored into one shared helper used by both affected tests (composability — avoids duplicating the shell logic twice).

**Resource cost:** trivial — a handful of lines in a test file, zero runtime/production cost. It saves future cost: a recurring ~0.4%-per-run false main-red alarm burns a P0 ticket and blocks the merge queue for every other pipeline in flight each time it rolls badly (compounding leverage — this is exactly the class of waste north star 1 and the merge-queue memory flag).

**Capability:** pure CI-reliability work; leaves Gil more capable by removing a recurring false alarm with no new surface for him to learn or verify by hand.

## Decisions

None — the fix is mechanical, already has a precedent idiom in the same file, and requires no design choice from the owner.

## Tests to write FIRST

Against the ticket's "How we'll try to break it," plus misuse it didn't name:

1. **New regression-guard test** — `test_corrupt_byte_fragment_always_changes_every_possible_byte_value` (or similar): run the new shell corruption fragment against a temp file for all 256 possible byte values at the target offset, asserting the resulting byte always differs from the original. Explicitly includes `0x58` ('X', 88) — the exact value whose coincidence caused the original bug — as a named anchor so this can't silently regress.
2. **`test_corruption_that_keeps_happening_fails_the_park_and_keeps_the_local_copy`** (existing, line 139) — must still raise `ColdError(VERIFY_FAILED)`, with `"big.bin"` in the message, local tree unchanged, and `catalog("eval-bench") is None` — unchanged assertions, now passing for a real reason instead of by luck.
3. **`test_a_file_corrupted_in_transit_is_caught_and_repaired_before_anything_is_deleted`** (existing, line 126) — must still pass after switching to the shared deterministic-corruption helper; this is the sibling test whose coverage was silently weakened by the same bug, so it needs the same fix even though it was never the one failing in CI.
4. **Full `lib/tests/test_cold_store.py` run**, not just the two touched tests, to catch any regression from the shared-helper refactor touching fixture/world state.
5. **Repeated/parallel run, not just once** — run the fixed tests under `pytest -n auto` (matching CI's `pytest-xdist` config) and repeat several times locally, since the prior flaky-test precedent (#1121) was specifically a parallel-run-only failure; confirms no residual nondeterminism now that corruption no longer depends on `os.urandom`'s output.
6. **Clean-checkout run** (ticket's explicit break-it bullet) — run the full Python suite from a fresh clone of the PR branch, not just in this worktree, before calling it done.
7. **"Didn't just hide the failure" check** (ticket's explicit break-it bullet) — diff review confirming no `skip`/`xfail`/widened tolerance/deleted assertion anywhere in the diff; the three original assertions in the target test (exception code, message substring, unchanged tree, `catalog is None`) are byte-for-byte unchanged, only the corruption mechanism changed.
8. **Full suite, not just cold_store** — run every Python test (and dashboard tests) before merge, per this ticket's own acceptance criterion ("the full suite passes on main in CI") and the "full suites before a hand-merge" rule, since this is a direct main-red fix-forward.

## Task List

1. Add a small shared helper in `lib/tests/test_cold_store.py` that builds the shell fragment: read the byte at a given offset in a target file (`dd ... | od -An -tu1`), compute its bitwise complement (`255 - byte`, same effect as the existing `^= 0xFF` idiom at line 275), and write it back with `dd conv=notrunc` — guaranteeing the byte always changes regardless of its original value.
2. Write the new regression-guard test (test #1 above) exercising that helper across all 256 byte values, anchored on byte `0x58`.
3. Replace the fixed `printf 'X' | dd ...` corruption in `test_a_file_corrupted_in_transit_is_caught_and_repaired_before_anything_is_deleted` (line 126-136) and in `test_corruption_that_keeps_happening_fails_the_park_and_keeps_the_local_copy` (line 139-151) with calls to the new shared helper.
4. Run `lib/tests/test_cold_store.py` alone (serial and `-n auto`), repeated several times, to confirm both tests now pass deterministically.
5. Run the full Python suite locally, then from a clean checkout of the PR branch, confirming `7572 passed` (the one previously-failing test now passing for real, nothing newly skipped).
6. Add the two design docs per repo convention: `docs/design/pipeline-g-eskayo-marvin-1623.md` (plan) and `docs/design/pipeline-g-eskayo-marvin-1623-tasks.md` (task list), matching the format used in #1495/#1347/#1455.
7. Open the PR naming `Closes #1623`, noting in the description that no revert was needed and no production code changed — root cause was test nondeterminism, not the exam-mode merge CI flagged.