## North-star fit

Reuses, rather than adds: `cold_store.drive_root()` and `cold_drive.probe()`/`check()` for "is MARVIN-Cold connected, unlocked, writable" (plan 4.4's venv-Python-only finding is already recorded there — I build on it instead of re-deriving it); `cold_store.Drive`'s free-space floor and `errno` set `_GONE` (`lib/cold_store.py:794`) for "the drive went away mid-write"; `lib/locations.py`'s `Catalog` (schema already generic enough — no changes needed) for the required per-root record; `cleanup_sweep.disposable_basetemp()` (`lib/cleanup_sweep.py:286`) and `pytest_temp_roots()` (`lib/cleanup_sweep.py:261`) as the one existing seam pytest already uses; and `Drive.scrub()`/`reconcile()` (`lib/cold_store.py:1096-1134`) extended rather than duplicated for the new live-directory namespace. ADR 0065 already classifies "npm/pip/SwiftPM caches" as **disposable**, so no new replacement-cost tier is invented.

Simplest sufficient approach: a single decision function (`pick_root`) that every call site asks "SSD or MARVIN-Cold, and why", rather than five bespoke integrations. No new daemon, no polling — the decision is made fresh at the point a build is about to run (trigger-based), matching `drive_root()`'s own style of a live, uncached diskutil check each call.

Resources: this is the fix for a disk that filled from 25 GiB to 260 MB in 8 hours and dropped the Mini off the network (north star 5 — a full disk is a failed machine). It spends a small, one-time, cached disk-speed measurement (not a real build run each time — that would be flaky and slow, which is also my best guess at why the last 3 automated attempts didn't reach a "passing comparison") to decide tier placement, and it spends no new background CPU.

Capability: this is infrastructure, not something Gil interacts with directly — it keeps the Mini usable so his own work (and MARVIN's) isn't interrupted by a frozen pipeline host. It leaves him more able, not less: no manual disk triage.

**Real constraint found while reading the code, which the previous attempts likely tripped on:** `cold_store.py:790` and `cold_drive.py:12-14` already record that macOS currently grants Removable-Volume TCC access to **only MARVIN's venv Python** — `/bin/sh`, `ls`, `tar`, `zstd` are refused (tested 2026-11-30). `npm`, `uv`, and `xcodebuild` are *also* separate, non-Python binaries. Pointing their cache env vars at the drive will not make them magically inherit Python's grant; macOS checks TCC per requesting executable. Pip, invoked today only as `python -m pip` (`lib/main_health.py:84`), and Hugging Face downloads, done via `urllib.request` inside `model_registry.py` (no separate CLI), **are** in-process venv Python and are not affected by this. This asymmetry is real, not a guess, and it changes what "route to the drive" can honestly mean for 3 of the 5 roots today — see Decision 1.

## Existing pattern reused (file : function)
- `lib/cold_store.py:drive_root()` — drive connectivity/lock check.
- `lib/cold_drive.py:probe()` / `check()` — write-capability probe with a cached trust window (`PROBE_TRUST_S`), and the exact "red card, clear message" idiom for a TCC refusal.
- `lib/cold_store.py:_GONE` — the errno set for "the drive went away mid-write".
- `lib/locations.py:Catalog` — no schema change; `put()`/`all()` already take arbitrary `kind`/`form` values.
- `lib/cold_store.py:Drive.scrub()` / `Drive.reconcile()` — extended for a second drive namespace (live dirs) alongside the existing `*.tar.zst` one.
- `lib/cleanup_sweep.py:disposable_basetemp()` / `pytest_temp_roots()` — the one call site pytest already uses.
- ADR 0065's replacement-cost table — no new tier.

## Tests first

New module `lib/build_cache_roots.py` gets its own test file, `lib/tests/test_build_cache_roots.py`. All drive/TCC/speed inputs are injected (no real disk I/O or real `npm`/`uv` binaries in a test), matching the `Callable`-field seam style already used in `cold_store.Store`/`Drive`.

**`pick_root(name, ...)` — the core decision, one test per break-scenario:**
1. Drive not connected (`drive_root()` returns `None`) → SSD default for every one of the 5 roots, and a loud (stderr) log line naming the reason — `cleanup_sweep.pytest_temp_roots` / TMPDIR cases.
2. Drive connected but locked → same: SSD, logged, no exception raised.
3. Drive connected, unlocked, but under the free-space floor → SSD, logged (reuses `Drive`'s existing floor, no new threshold invented).
4. Drive connected, space OK, but the write-probe fails (simulated `PermissionError`, matching `cold_drive.check()`'s own TCC-refusal path) → SSD, logged — this is the explicit "TCC" attack in the ticket.
5. Drive connected and writable but a python-owned **temp** root (pytest basetemp, build TMPDIR) → always offered the drive regardless of the speed verdict (the rule: temp output always goes to HDD when the drive is usable).
6. Drive connected and writable, a **cache** root, speed benchmark says HDD ≤10% slower than SSD → cache root also on the drive.
7. Drive connected and writable, a **cache** root, speed benchmark says HDD >10% slower → cache root stays on SSD, temp roots still go to the drive (the ticket's exact split).
8. No benchmark on record yet → conservative default: temp → HDD, caches → SSD (never guesses a "fast enough" verdict it hasn't measured).
9. An external-binary cache root (npm/uv) on a machine where the per-binary write-probe has never passed → SSD, logged, and the record notes why (`blocked_by: tcc`) rather than silently doing nothing.
10. Bad/empty/malformed `name` passed to `pick_root` → raises a clear `ValueError`, nothing touched (misuse case).
11. Catalog write for the chosen root happens exactly once per decision and is idempotent on a repeat call with the same inputs (concurrency/repeats case) — uses `Catalog.put()`'s existing `INSERT OR REPLACE`, so this is really "assert no duplicate rows," not new locking.
12. Two `pick_root()` calls for the *same* root from two processes at once never corrupt the catalog (SQLite's own `timeout=30` connection locking, already exercised by `test_cold_drive_mover.py:test_two_movers_at_once_the_second_is_refused` for the mover lock; here I assert the catalog itself, not a new lock, since caches are meant to be shared concurrently — same as `~/.npm/_cacache` today).

**`SpeedBenchmark` (the 10% comparison):**
13. Injected `time_write` seam returns HDD exactly 10% slower than SSD → boundary is "not more than 10%", so still counted as fast enough (hot caches eligible).
14. Injected HDD 11% slower → caches excluded, temp unaffected.
15. A write of 0 bytes / a zero-duration SSD measurement (division-by-zero misuse case) → doesn't crash, returns "unknown"/conservative (caches stay SSD).
16. A stored benchmark result is re-used (no second disk write) within its trust window; re-measured once stale — mirrors `cold_drive._recent_pass`/`_record_pass`, same test shape as `test_cold_drive_health.py:test_probe_result_is_reused_within_the_hour`.
17. A corrupt/unreadable benchmark state file is treated as "no benchmark yet", never a crash (malformed-input case, mirrors `cold_drive`'s `(OSError, ValueError, KeyError, TypeError)` catch).

**`disposable_basetemp_run()` (replaces `disposable_basetemp()`'s bare context-manager; the 3 existing call sites migrate):**
18. Drive usable → basetemp is created under the drive's build-cache temp root; the yielded `run(args)` is called once; the path is removed after, same as today's `disposable_basetemp_creates_and_cleans_up`.
19. Drive usable at pick time but `run()` raises an `OSError` whose errno is in `cold_store._GONE` (drive unplugged mid-run) → retried exactly once with a fresh SSD basetemp; the build still produces a result (the ticket's "build killed mid-run... build still passes" case, half of it — the other half is covered by test 21).
20. `run()` raises any *other* exception (a real test failure, not a drive-loss signal) → propagates unchanged, no silent retry-masking of a real failure (misuse case: don't swallow unrelated errors).
21. A basetemp directory left behind by a build killed mid-run (SIGKILL, no `finally` ran) is found and removed by the **existing** `cleanup_sweep.trim_pytest_temps()` sweep the next time it runs — achieved by making the HDD build-temp root one of `pytest_temp_roots()`'s candidate roots when the drive is connected, so no new sweep is written; one test asserts the HDD root is included only when `drive_root()` says the drive is present.
22. Two concurrent `disposable_basetemp_run()` calls (two builds at once) never collide on the same path — same uuid4-suffix mechanism as today, just under a different parent; mirrors the existing `test_disposable_basetemp_creates_unique_names`.
23. Huge/malformed input: `run` is `None`, or the basetemp parent can't be created (permission error on both SSD and HDD) → raises clearly, never leaves a half-made directory (checked via no leftover dir after the exception).

**`Drive.scrub()` / `Drive.reconcile()` extension (live-dir namespace):**
24. `reconcile()` lists a directory under the drive's build-cache namespace that has no catalog record as an orphan, same as it already does for an unregistered `.tar.zst` — this is the literal acceptance criterion "nothing appears on the drive without a record (scrub/reconcile finds none)".
25. `scrub()` on a `form == "live-dir"` record whose directory is gone from the drive marks it `missing` (parallel to the existing archived-file "missing" path), and does **not** attempt a sha256 check against a directory that's expected to keep changing (a structurally different check from the archive path — tested separately so the two never get conflated).

**HF cache / rebuildable-vs-model classification (Decision 2 surfaced by a test, not guessed):**
26. A test documents the current conflict: `disk_ledger.measure_categories()` counts all of `~/.cache/huggingface` under `models` (`lib/disk_ledger.py:151`), while this ticket calls the same path a disposable build cache — the test asserts `pick_root("hf_cache")` only ever touches a build-scoped sub-path (not the whole directory `model_registry.py` treats as a pinned model store), so the two categorizations can't silently collide regardless of how Gil answers Decision 2.

## Decisions

<!-- marvin:decisions -->
### tcc_scope: npm, uv and Xcode's `xcodebuild` are separate binaries from MARVIN's venv Python, which is the only program macOS has granted Removable-Volume access to today (tested 2026-11-30, `lib/cold_drive.py:12`). How should this ticket treat those three caches?
- [ ] A: Wire them through the same `pick_root()` path as the others, gated by a real per-binary write-probe (e.g. `npm cache verify --cache <dir>`, `uv cache clean --cache-dir <dir>`); they'll land on SSD on real hardware until each binary is separately granted access, and self-correct the day it is, with no further code change.
- [ ] B: Same as A, but skip Xcode/`xcodebuild` specifically — there's no safe no-op write to probe `-derivedDataPath` with, so gate it behind a config flag you flip by hand once you've granted it access, rather than an automatic probe.
- [ ] C: Leave npm/uv/Xcode cache routing out of this ticket entirely; land only the two roots that are already venv-Python-owned today (pytest basetemp, build TMPDIR, plus pip/HF caches which also run in-process) and file a follow-up once TCC is granted for the rest.

### hf_cache_scope: `disk_ledger.py` currently counts the whole `~/.cache/huggingface` tree under `models` (ADR 0065 "costly" tier: slow to replace), but this ticket calls it a disposable build cache. Which should move to MARVIN-Cold?
- [ ] A: Only a build-scoped download cache (a separate `HF_HOME` set for pipeline subprocesses), leaving your existing pinned model store exactly where it is.
- [ ] B: The whole `~/.cache/huggingface` tree, reclassifying it as disposable for every use, not just pipeline builds.

## Task List

1. `lib/build_cache_roots.py`: define the 5 roots (`pytest_basetemp`, `build_tmpdir`, `npm_cache`, `xcode_derived_data`, `pip_cache`/`uv_cache`/`hf_cache`) with kind (`temp`/`cache`), SSD default, replacement cost (`disposable`, per ADR 0065), and whether the root is written by venv Python in-process or by a separate binary.
2. `pick_root(name)`: drive-connectivity + lock + free-space gate (reuse `cold_store.drive_root()` / `Drive`'s floor), write-capability gate (reuse `cold_drive.probe()` for python-owned roots; a per-binary real no-op write probe, cached with a trust window like `cold_drive`'s, for npm/uv — scope per Decision 1), speed gate for `cache`-kind roots only (temp always eligible when the drive is usable). Writes/updates one `locations.Catalog` record per decision (`form="live-dir"`, `kind`, `tier`, `replacement_cost="disposable"`). Loud stderr line on every SSD fallback, naming why.
3. `SpeedBenchmark`: one-time (cached, trust-windowed) measured comparison of a representative write+read on the drive vs. the SSD temp root; injectable timer seam; 10%-slower threshold decides whether `cache`-kind roots are eligible for the drive.
4. Replace `cleanup_sweep.disposable_basetemp()` with `disposable_basetemp_run(run)`: picks the root via `build_cache_roots`, creates the basetemp, calls `run(args)`, cleans up; retries once on SSD if `run` raises an `OSError` in `cold_store._GONE` while the basetemp was on the drive. Migrate its 3 call sites (`build_type_measure.py` ×2, `conflict_repair.py` ×1).
5. `cleanup_sweep.pytest_temp_roots()`: include the drive's build-temp root as a sweep candidate when the drive is connected, so a basetemp orphaned by a killed build is swept the next night with no new job.
6. Route the build's `TMPDIR` the same way at its one real call site (`evidence_capture.py`'s `_with_build_folder`, used for `-derivedDataPath`), using `pick_root("build_tmpdir")` / `pick_root("xcode_derived_data")` per Decision 1.
7. Route npm cache (`npm_config_cache` env var) at its pipeline call sites (`node_modules_seed.py`, wherever `npm install`/`npm ci` run for a ticket build) and pip/uv/HF cache env vars at theirs, per Decisions 1 and 2.
8. Extend `Drive.scrub()` to check `form == "live-dir"` records (existence + size, no checksum) and mark missing ones, without disturbing the existing `tar.zst` checksum path.
9. Extend `Drive.reconcile()` to list unregistered directories under the drive's build-cache namespace as orphans, alongside the existing `*.tar.zst` orphan scan.
10. Write all tests from the list above first (`lib/tests/test_build_cache_roots.py`, plus the migrated assertions in `lib/tests/test_pytest_basetemp_hygiene.py`, `lib/tests/test_cold_drive_mover.py`), confirm each fails against current code, then implement 1–9 to turn them green.
11. Update `CONTEXT.md`'s "Cold store" section with the new live-directory namespace and `disposable_basetemp_run`, and `config/cold_store.json`'s `drive` block with whatever Decision 1/2 settle on.