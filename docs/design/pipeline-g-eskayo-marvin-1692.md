## North-star fit

**Reuses before adding anything new:**
- `cold_store.Drive`'s existing `build-cache/` convention: `Drive.reconcile()` (`lib/cold_store.py:1179-1184`) already excludes `build-cache/` from its orphan scan, and `cleanup_sweep.pytest_temp_roots()` (`lib/cleanup_sweep.py:302-337`) already looks for `<drive_root>/build-cache`. Nothing currently *writes* there — that's the gap this ticket closes, not a new convention.
- The real drive-health primitive, `cold_drive.check()` (`lib/cold_drive.py:128`, green/yellow/red/unknown) and `cold_store.drive_root()` (`lib/cold_store.py:797`), already does exactly the "is the chosen home usable" check `build_cache_root.temp_root()` needs. Today it's unused there — `temp_root()`'s only two real callers (`cleanup_sweep.disposable_basetemp()` line 351, `sandbox_orchestration.execute_ticket()` line 190) both pass `drive=None`, which forces `status="unknown"` every time, which is the literal bug in the ticket's "Where it is today."
- `disk_triggers.reclaim()`/`thin_backed_up_snapshots()` (`lib/disk_triggers.py:120-169`) plus the nightly `cleanup_sweep.thin_local_snapshots()` (`lib/cleanup_sweep.py:1217`) **already implement** the "snapshots-now" decision (thin automatically, logged via `disk_triggers.record()`/sweep notes) end to end. No new code needed for that decision — see below.
- `cleanup_sweep.trim_pytest_temps()` (line 436) is the pattern item 3 generalizes (age + `_open_paths()` lsof-safety + `_tree_bytes()`), rather than a new mechanism.
- `dashboard/test/support/temp_home.js`'s `makeTestHome`/`removeTestHome` (process-exit cleanup, "refuse to remove anything not ours" guard) is the exact existing pattern for item 2's JS side — not a new idea.
- `conftest.py`'s `_no_du_on_the_real_home` style (assert-and-raise autouse fixture) is the pattern for the new Python-side temp-leak guard.
- `merge.js`'s `execFileAsync(VENV_PYTHON, [SCRIPT, ...]).catch(() => {})` bridge (already used by `nodeModulesCache.seed/store`) is the pattern for wiring the merge gate's clones to `build_cache_root` from JS.

**Simplicity:** one bug fix in `build_cache_root.temp_root()` (wire the real drive check instead of a hardcoded "unknown") fixes two of the three callers named in the ticket (`pytest_basetemp` via `cleanup_sweep`, `build_tmpdir` via `sandbox_orchestration`) for free, with no change to either caller. Only the merge gate's JS clones need new wiring.

**Resource cost:** moving GB-scale homes (basetemp, build_tmpdir, gate clones) to the slower cold drive is worth it (per the owner's decision); the JS unit-test fixtures (`gh-feed-`, `mrhist-`, `fake-real-home-`, KB-scale) are **not** moved there — reusing a spinning HDD for hundreds of tiny per-test dirs would slow every CI/gate run for no disk-pressure benefit. They stay on the SSD but get reliable single-root cleanup, same as `makeTestHome`.

**Correction to the ticket's own text:** item 2 says "tests ... use pytest's `tmp_path`". I traced the specific leak prefixes the owner measured (`gh-feed*`×2378, `mrhist*`×1584, `gh-feed-w*`×1430, `fake-real-home*`×432) to **JS/vitest** test files (`dashboard/test/github_feed.test.js`, `mr_history.test.js`, `github_feed_writer.test.js`, `test_home_guard.test.js`) that call `mkdtempSync(tmpdir(), prefix)` with **zero cleanup** (no `afterEach`/`afterAll`, no `rm`), not Python pytest tests. The `marvin-pytest_basetemp*`×704 figure is `build_cache_root`'s own bug (item 1). The `gate*`×895 figure is the merge gate's real clones (also item 1). Pytest-side, I found exactly two genuine leaks: `test_memory_disk_check_race_with_admission_lock` and `test_second_vm_refused_memory_when_first_already_took_headroom` in `lib/tests/test_box_build.py`, which call bare `tempfile.mkdtemp()` with no cleanup at all. I'm building hygiene fixes for **both** languages; the `tmp_path` fix applies narrowly to the two Python tests, and a JS-equivalent (single per-run root + guard) to the four JS files — more faithful to what's actually leaking.

**Leaves the user more capable:** yes — stops a P0 outage mode (dispatch starving all night) at its source, with no behavior change for anyone except disk reporting now being honest and a handful of JS tests getting correct cleanup.

**Machine:** implemented and run in CI on this worktree; the acceptance criterion ("stays green on the Mini for 7 days") is verified for real on the Mac mini only, since that's where the cold drive and the Time Machine snapshot pressure actually exist. `cold_drive.check()` already no-ops (`None`) cleanly on machines with no cold drive configured (laptop), so none of this changes behavior there.

## Decisions

Both decisions in the issue are already answered by the owner (temp-home → MARVIN-Cold; snapshots-now → yes, automatic). I traced "snapshots-now" to already-shipped code (`disk_triggers.reclaim()` + nightly `thin_local_snapshots()`), so no new owner decision is needed there either. Nothing in my design introduces a new open question for the owner — no Decisions section is carried in the PR.

## Tests to write first

**`lib/tests/test_build_cache_root.py`** (rewriting the stub's `MockDrive` to carry a real mount path, since today's tests only check the tier label, never the real path):
1. Drive green/yellow + real mount path present → path is created under `<mount>/build-cache/`, `tier="hdd"`.
2. Drive red/unknown/missing/not-configured-on-this-machine → SSD fallback (`tempfile.mkdtemp`), `tier="ssd"`.
3. Drive reports green but the mount vanished between the check and the `mkdtemp` call (unmount mid-call) → falls back to SSD, never creates anything directly in the drive's top-level mount folder itself.
4. Two concurrent calls for `build_tmpdir` (simulating two ticket runs on one machine) get two different directories on the same drive — no path collision.
5. Fallback reason is printed to stderr exactly once per `name` per process, even across repeated calls and across both `pytest_basetemp` and `build_tmpdir` falling back independently.
6. Second call for the same name returns the cached path without re-probing the drive.
7. Unknown `name` raises `ValueError` (existing).
8. The drive-health lookup itself raising (diskutil/subprocess failure) is caught — falls back to SSD, logs the reason, never raises out of `temp_root()`.
9. Catalog record fields unchanged (`kind`, `replacement_cost`, `tier`, `size_raw=None`) (existing, kept).

**`lib/tests/test_sandbox_orchestration.py`**:
10. `build_tmpdir`'s cleanup (`finally: shutil.rmtree`) only removes this call's own unique subfolder, never a sibling concurrent run's folder under the same parent.

**`dashboard/test/merge.test.js`** (or wherever `merge.js` is tested):
11. `gateClones.root()` resolves via the Python bridge to `build_cache_root`'s chosen home when it succeeds.
12. Bridge failure/timeout/non-zero exit → falls back to `tmpdir()`; a merge is never blocked or thrown by this.
13. Existing `sweepGateClones`/`makeGateClone` behavior is unaffected (regression).

**`lib/tests/test_disk_ledger.py`**:
14. No `tmutil` available → snapshot line is absent/zero, "other" unaffected (today's behavior preserved).
15. Zero local snapshots → contributes 0, no crash.
16. A mix of `com.apple.TimeMachine.*` and `com.apple.os.update-*` snapshots → both counted (reported separately), `diskutil` output that can't be parsed for sizes → count-only, no byte figure guessed.
17. `with_other()` subtracts the new `snapshot_held` key from "other" the same way it already subtracts `system_volumes`/`swap_vm` (extends existing test).

**`lib/tests/test_cleanup_sweep.py`** (new `trim_leaked_test_temps()`):
18. A folder matching a known leak prefix, older than 24h, no open file handle → removed, bytes counted.
19. Same but written within the last 24h → kept.
20. Same but a process has an open file inside it (lsof) → kept (never remove live state).
21. `_open_paths()` unreadable (lsof denied) → nothing removed, matches `trim_pytest_temps`'s existing fail-safe.
22. A folder in `$TMPDIR` that doesn't match any known prefix → never touched.
23. A fresh/active `mr-merge-gate-*` clone (recent mtime) → kept by the age check alone, no JS-side awareness needed.

**`dashboard/test/support/temp_root.test.js`** (new JS shared-root helper, modeled on `temp_home.js`):
24. Creates one root per vitest run, removed via `process.on('exit')`.
25. Refuses to remove anything that isn't its own root (mirrors `removeTestHome`'s existing guard).
26. `github_feed.test.js`/`mr_history.test.js`/`github_feed_writer.test.js`/`test_home_guard.test.js`'s temp-dir helpers create inside this root, not directly in `os.tmpdir()`.
27. The new guard detects and fails when a test *does* leak a folder straight into the real `tmpdir()` (inject one deliberately in a throwaway test).
28. The guard ignores entries that were already in `tmpdir()` before this run started (no false positive on a dirty tmp from a prior crash).
29. The guard doesn't false-positive on `MARVIN_TEST_HOME`'s own `marvin-test-home-*` directory and its own exit-time removal ordering.

**`lib/tests/conftest.py`** (new Python-side guard, modeled on `_no_du_on_the_real_home`):
30. An autouse fixture that snapshots the real `$TMPDIR` top level before each test and asserts no new, non-basetemp entry exists after — fails the test by name when one does.

## Task List

1. `lib/build_cache_root.py`: rewrite `temp_root()` to call the real `cold_drive.check()` + `cold_store.drive_root()` when `drive=None` (today's always-`None` default), place green/yellow results at `tempfile.mkdtemp(dir=<mount>/build-cache, prefix=f"{name}-")` (mkdir the `build-cache` parent first), keep the SSD `tempfile.mkdtemp()` fallback for red/unknown/missing, and log the fallback reason once per `name` per process (a module-level set, not per-call).
2. `lib/tests/test_build_cache_root.py`: replace the `MockDrive.check()`-returns-a-bare-string stub with a drive stand-in that also carries a `root` mount path, and write tests 1–9 above.
3. `lib/tests/test_sandbox_orchestration.py`: write test 10; confirm no change needed to `sandbox_orchestration.py` itself beyond what step 1 already fixes (it already calls `temp_root("build_tmpdir", drive=None, ...)`).
4. `dashboard/webhook-server/merge.js`: add a `BUILD_CACHE_ROOT_SCRIPT` constant and a `python build_cache_root.py build_tmpdir` CLI entry point (small addition to `build_cache_root.py`'s `if __name__ == "__main__"`), change `gateClones.root` to an async bridge via `execFileAsync(VENV_PYTHON, [...]).catch(() => tmpdir())`, and adjust the one `root = gateClones.root()` default-param call site in `sweepGateClones` to `await` it.
5. Write/adjust `dashboard/test/merge.test.js` tests 11–13.
6. `lib/disk_ledger.py`: add a `snapshot_categories()` helper (reusing `_bounded()`) that runs `tmutil listlocalsnapshots /` and `diskutil apfs listSnapshots /`, returns a `snapshot_held` KB figure only when sizes are cleanly parseable (else 0, never guessed) plus TM/os-update counts as `extra` fields; wire its `snapshot_held` into `measure_categories()`'s `result` dict next to `system_volumes`/`swap_vm` so `with_other()` picks it up automatically; pass counts through `run_daily_ledger()`'s `extra`.
7. Write `lib/tests/test_disk_ledger.py` tests 14–17.
8. `lib/cleanup_sweep.py`: add `trim_leaked_test_temps()` (generalizing `trim_pytest_temps`'s age/lsof-safety pattern) over a config-driven prefix list (`gh-feed-`, `gh-feed-w-`, `mrhist-`, `fake-real-home-`, `marvin-test-home-`, `mr-merge-gate-`, `mr-baseline-`, `marvin-pytest_basetemp-`/`marvin-build_tmpdir-`), scanning `pytest_temp_roots()`'s same candidate locations; wire it into `run_daily_sweep()` beside `trim_pytest_temps()`.
9. Write `lib/tests/test_cleanup_sweep.py` tests 18–23.
10. `dashboard/test/support/temp_root.js` (new): a `makeTestTmpRoot()`/`removeTestTmpRoot()` pair modeled on `temp_home.js`, wired into `dashboard/vitest.config.js` the same way `MARVIN_TEST_HOME` is, exposing e.g. `process.env.MARVIN_TEST_TMP`.
11. Update `github_feed.test.js`, `github_feed_writer.test.js`, `mr_history.test.js`, `test_home_guard.test.js` to create their scratch dirs under `process.env.MARVIN_TEST_TMP` instead of `tmpdir()` directly.
12. Extend `dashboard/test/support/assert_temp_home.js` (or add a sibling setup file) with the leak guard: snapshot real `tmpdir()` top level at suite start, assert no new non-`MARVIN_TEST_TMP` entry at suite end.
13. Write `dashboard/test/support/temp_root.test.js` tests 24–29.
14. `lib/tests/test_box_build.py`: convert the two bare `tempfile.mkdtemp()` leaks to the `tmp_path` fixture.
15. `lib/tests/conftest.py`: add the autouse real-`$TMPDIR` leak guard (test 30), exempting this run's own basetemp the same way `_no_du_on_the_real_home` already exempts it (lines 109–116).
16. Run the full Python suite and the full dashboard/vitest suite once each on the Mac mini, confirm `$TMPDIR` returns to its starting folder count and free space returns to its starting value within one snapshot interval (the acceptance criterion), and record disk:build-floor health staying green.