## North-star fit

**Reuses:**
- `cold_store.drive_root()` / `cold_store.Drive` (`lib/cold_store.py`) — the drive-presence, floor-space and TCC-tested pattern ("only the venv Python touches the drive," tested 2026-11-30) this ticket must extend, not replace.
- `lib/locations.py`'s `Catalog` (generic `FIELDS`/`put`/`get`, already stores non-"worktree" `kind` values with no schema change needed).
- `cleanup_sweep.pytest_temp_roots()` / `disposable_basetemp()` / `trim_pytest_temps()` (`lib/cleanup_sweep.py:261-405`) — the existing basetemp-root-and-sweep machinery; this ticket widens its root list rather than inventing a second one.
- `evidence_capture._with_build_folder()` (`lib/evidence_capture.py:318-327`) — the existing per-build Xcode temp-folder pattern (CONTEXT.md's #49 fix).
- `disk_trim.py`'s own path constants (`_trim_npm`, `_trim_pip`, `_trim_xcode_derived_data`, `NEVER_TRIM`) — these are the canonical "npm cache / pip cache / Xcode DerivedData" locations already named in this codebase; the ticket's four cache/temp items map onto them directly, so the plan points at existing paths instead of guessing new ones.
- `lib/model_registry.py` / `config/models.json` — already the registry for `~/.cache/huggingface` (FLUX, specter2, MiniLM, …), already marked `NEVER_TRIM` (ADR 0065 "costly" tier: redownloadable but slow/big, never deleted automatically). This ticket relocates rather than invents a deletion policy for it.
- ADR 0065's tier vocabulary ("npm/pip/SwiftPM caches" = **disposable**; big model downloads = **costly**) for every new catalog record's `replacement_cost`.

**Simplest sufficient approach:** one small new module (`lib/build_cache_roots.py`) that resolves each root (HDD-if-safe, else SSD-with-a-log-line) and writes one catalog record per root — no new copy/verify/delete machinery, because these are *live* directories builds read and write continuously, not one-shot archives like `Drive.pack()`'s worktree leftovers. Everything else is wiring: pointing existing call sites' `env=` at the resolved roots.

**Where it spends vs. saves:** one throughput probe (write ~50-100 MB, timed) cached in a small state file, re-run at most daily — negligible compute, saves the Mini's SSD from the churn that took it from 25 GiB to 2 GiB in one afternoon (2026-12-01).

**A hard finding that changes scope — read before building:** `cold_store.py`'s own tested note (2026-11-30) is that *only the venv Python's executable* has macOS's "Removable Volumes" TCC grant — `/bin/sh`, `tar`, `zstd`, `ls` are all refused there. That's why `Drive.pack()` is written in pure Python with no subprocess for the archive step. Checking every call site this ticket must touch:

| Item | Who actually writes the bytes | TCC-safe today? |
|---|---|---|
| pytest basetemp (`disposable_basetemp`) | the venv Python (`$VENV_PYTHON -m pytest`) | **yes** |
| the build's TMPDIR (general scratch, `tempfile.mkdtemp`) | the venv Python | **yes** |
| pip cache (`~/.cache/pip`) | `setup.sh` runs `"$VENV_PYTHON" -m pip`, i.e. pip-the-python-module | **yes** |
| Hugging Face cache (`~/.cache/huggingface`) | `huggingface_hub`/`transformers` inside Python (`portfolio_flux.py`, paper-dive) | **yes** |
| uv cache | only used on `mac-mini-2012` and the Linux builder VM today (`provision.sh`) — macOS TCC doesn't apply there, and it's never invoked on the real Mini | **n/a today** |
| npm cache (`~/.npm/_cacache`) | the `npm`/`node` binary itself (`node_modules_seed.npm_install` shells to `["npm", "install", ...]`) | **no** — node has never been granted the drive |
| Xcode DerivedData for pipeline builds (`evidence_capture._with_build_folder`) | `xcodebuild` itself | **no** — Xcode has never been granted the drive |

So three of the five named items (pytest basetemp, build TMPDIR, pip cache) plus HF are safe to route today with the existing grant; npm's cache and Xcode's DerivedData are not — moving them without a new grant would make every dashboard/iOS build fail with "Operation not permitted" the moment the drive is live, which fails the ticket's own "the build still passes" rule. This is a real prerequisite gap, not a coding task, so it goes in Decisions below rather than being guessed around.

**Capable, not passive:** this is infrastructure Gil never has to think about again once shipped — it removes a recurring manual "free up the Mini by hand" chore (the ticket's own framing: "buys hours; moving the churn off the SSD fixes it").

## Decisions

<!-- marvin:decisions -->
### tcc-grant: npm and Xcode need their own "Removable Volumes" TCC grant before their caches can move — how should this ticket handle that gap?
- [ ] Grant it now: before this PR ships, grant `/usr/local/bin/node` (or the specific npm shim) and `Xcode.app`/`xcodebuild` access to MARVIN-Cold in System Settings → Privacy & Security → Files and Folders, then this ticket routes all five items
- [ ] Ship the three TCC-safe items now (pytest basetemp, build TMPDIR, pip + Hugging Face caches); leave npm cache and Xcode DerivedData on the SSD, tracked as a follow-up ticket once the grant exists
- [ ] Ship the three TCC-safe items now, and also move npm cache + DerivedData's *parent directories* to the drive but leave empty SSD symlinks as a safety net — no, this doesn't work around TCC (the grant is per-executable, not per-path), listed only to rule it out

### npm-cache-identity: "the npm cache" the ticket names — which store is in scope?
- [ ] `~/.npm/_cacache` only (npm's own package-download cache; already named by `disk_trim._trim_npm`) — blocked by the tcc-grant decision above either way
- [ ] Also `node_modules_seed.CACHE_ROOT` (`~/.cache/marvin/node_modules`, MARVIN's own clone-cache for `node_modules`) — its writer is `cp -cRP`, a separate binary, so it carries the *same* TCC gap and the same decision above applies to it too

### hf-migration-timing: `~/.cache/huggingface` already holds real data today (FLUX 6.5 GB, specter2, MiniLM, leftover exo models) that nothing currently deletes (ADR 0065 `NEVER_TRIM`). Moving it means relocating existing bytes, not just redirecting new ones.
- [ ] Migrate the existing folder automatically the first time this ships (copy → verify → swap to a symlink, the same safety pattern as `cold_store.Store.park`), refusing if anything has it open (reuse `files_in_use`)
- [ ] Only redirect new downloads to the drive; leave the existing `~/.cache/huggingface` on the SSD until Gil runs a one-time migration command by hand

## Tests (written first)

Against the ticket's **How we'll try to break it** list, plus the extra misuse cases the north-star rules require:

1. `test_drive_missing_falls_back_to_the_ssd_default_and_logs_it` — `drive_root()` returns `None` → every TCC-safe root (tmp, pip, HF) resolves to today's SSD path, a log line is written, build env still returns a usable dict.
2. `test_drive_present_but_locked_falls_back_the_same_way` — `drive_root()` sees a mounted-but-locked volume (reuse `cold_drive.diskutil_info`'s `Locked` field, as `cold_store.drive_root()` already checks) → same fallback + log, no raise.
3. `test_drive_below_the_free_space_floor_falls_back_instead_of_growing_further` — `free_bytes(root) < DRIVE_FLOOR_BYTES` → resolves to SSD even though the drive is mounted and unlocked.
4. `test_two_concurrent_resolve_and_basetemp_calls_never_collide` — two `disposable_basetemp()` calls with TMPDIR overridden to the same resolved HDD root produce distinct, non-overlapping paths (extends the existing `test_disposable_basetemp_creates_unique_names` pattern onto the new root).
5. `test_a_killed_builds_leftover_hdd_basetemp_is_swept_the_next_night` — a stale `pytest-of-*`/`marvin-pytest-*` folder under the *resolved HDD tmp root* (not just the SSD one) is found and removed by `trim_pytest_temps()` once `pytest_temp_roots()` is widened to include it; an in-use one (lsof) is kept, matching the existing "a process has a file open inside it" branch.
6. `test_every_resolved_root_gets_one_catalog_record_with_kind_and_replacement_cost` — after resolving all roots, `locations.Catalog` has one record per root, `kind` in `{"cache", "temp"}`, `replacement_cost` matching ADR 0065 (`"disposable"` for tmp/pip/npm, `"costly"` for huggingface), and a `size_raw` that isn't `None`.
7. `test_reconcile_flags_an_unrecorded_folder_under_build_cache_as_an_orphan` — a stray directory dropped under `<drive>/build-cache/` with no matching catalog record is reported by `Drive.reconcile()`'s orphan list and never deleted (extends the existing `*.tar.zst`-only orphan scan).
8. `test_speed_check_keeps_hot_caches_on_ssd_when_the_hdd_is_more_than_ten_percent_slower` — a stubbed throughput measurement (HDD write time > 1.10 × SSD write time) → pip/HF resolve to the SSD even though the drive is present, unlocked and has headroom; tmp/basetemp still resolve to the HDD regardless (ticket's explicit carve-out).
9. `test_speed_check_result_is_cached_and_not_remeasured_on_every_call` — calling the resolver twice in quick succession only writes/times the probe file once; a stale cached result past its re-check window is remeasured.
10. `test_npm_and_xcode_derived_data_stay_on_the_ssd_until_their_tcc_grant_exists` — given the Decisions outcome, assert the two TCC-blocked roots still resolve to their current SSD paths (`~/.npm/_cacache`, the per-build Xcode temp folder) and are still recorded in the catalog with `tier="ssd"` and a reason string, satisfying "nothing appears on the drive without a record" for the *excluded* items too.
11. `test_bad_empty_or_malformed_drive_config_never_raises` — a `config/cold_store.json`/`cold_drive` config with a missing `uuid`, wrong `host`, or unreadable JSON resolves every root to SSD defaults rather than raising (mirrors `cold_store.load_config`'s existing except-and-default style).
12. `test_huggingface_migration_refuses_while_a_process_has_the_cache_open` — (if the hf-migration-timing decision picks "migrate automatically") reusing `files_in_use`/`busy()`-style checking, a model file open under `~/.cache/huggingface` refuses the one-time copy-and-swap, leaving the original untouched.
13. `test_a_build_that_never_calls_the_resolver_is_unaffected` — a call site that doesn't opt in (e.g. an unrelated script) still sees the untouched real `os.environ`; resolving is opt-in per call, never a global monkeypatch of `os.environ` itself.
14. `test_pipeline_floor_is_respected_on_restore_as_well` — reuses `Drive`'s existing `local_min_free_bytes` check so nothing this ticket adds can push the Mini's SSD back under the pipeline's own disk floor when something is pulled back from the drive.

## Task List

1. Add `lib/build_cache_roots.py`: `resolve(name, kind, *, default_ssd_path, replacement_cost, source_of_truth, needs_tcc=False) -> (Path, dict-of-notes)` — checks `cold_store.drive_root()`, the `DRIVE_FLOOR_BYTES` floor, and (for `kind="cache"`) the cached speed-check result; falls back to `default_ssd_path` with a logged reason on any failure; never raises.
2. Add the speed-check helper (`measure_hdd_vs_ssd_write_speed()` + a small cached-result file under `~/.agents/var/build-cache/speed-check.json`, re-measured once per day or on a new drive mount) and wire the ">10% slower keeps caches on SSD, temp still moves" rule.
3. Add `record_in_catalog(root_records)` in the same module: one `locations.Catalog.put()` per resolved root (`kind`, `tier`, `location`, `replacement_cost`, `source_of_truth`, `size_raw` from a bounded `du`), called once per `cleanup-sweep` run (reuse `disk_ledger.du_kb`'s bounded-timeout pattern), not per build.
4. Widen `cleanup_sweep.pytest_temp_roots()` to include the resolved HDD tmp root as a candidate (so `trim_pytest_temps()`'s nightly sweep covers it), and make `disposable_basetemp()`'s `owner_dir` prefer the resolved root over the raw `tempfile.gettempdir()`.
5. Wire the resolved TMPDIR/pip/HF env into the build-measure call sites that invoke the venv Python: `build_type_measure.py` (`measure`, `PairedMeasure._pytest`), `affected_tests.py:186`, `auto_merge_regression.py:75`, `conflict_repair.py:118`, `main_health.py:100`, `mutation_check.py:159`, `rule_checks.py:127` — pass the merged env through their existing `env=` kwarg to `capture_test_results`/`subprocess.run` rather than mutating `os.environ`.
6. Add `lib/locations.py`-compatible records for the two TCC-blocked roots too (`tier="ssd"`, a `source_of_truth` note naming the TCC gap), per decision `tcc-grant`.
7. If `tcc-grant` picks "grant now": wire `evidence_capture._with_build_folder()`'s `tempfile.mkdtemp(prefix=...)` and `node_modules_seed.npm_install`'s cache/`cp` destination to the resolved roots as well; if it picks "ship three now," skip this step and open the follow-up ticket instead.
8. Extend `cold_store.Drive.reconcile()`'s orphan scan to also walk `<root>/build-cache/*` top-level entries against the catalog's recorded `location`s (alongside the existing `*.tar.zst` scan).
9. If `hf-migration-timing` picks "migrate automatically": add the one-time copy→verify→symlink-swap for `~/.cache/huggingface`, reusing `cold_store.Store`'s `busy()`/`files_in_use` check and verify-before-delete shape; otherwise add the manual migration CLI command only.
10. Update `config/models.json` locations only if the HF migration makes the physical path change (a symlink keeps the existing `"~/.cache/huggingface..."` strings valid with zero changes elsewhere).
11. Add the tests listed above (`lib/tests/test_build_cache_roots.py`, plus the `trim_pytest_temps`/`reconcile` extensions in their existing test files), following the existing autouse `_no_real_cold_drive` / `_isolate_sweep_home` fixtures so nothing touches a real Mac's drive or `$TMPDIR`.
12. Document the new roots and the TCC limitation in `CONTEXT.md`'s cold-store section (next to the 2026-11-30 TCC note) so the next person reads the constraint before trying to "just" route Xcode's cache too.