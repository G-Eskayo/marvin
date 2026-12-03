Good, this confirms the test conventions (fixtures injecting fake `diskutil_info`/config, `tmp_path` for state files). I have enough to write the plan now.

---

## North-star fit

**Reuses before adding anything new:**
- `lib/cold_store.py::drive_root()` — the existing "is the cold drive connected, unlocked, and ours to use right now" check; the new code never re-probes `diskutil`/config itself.
- `lib/cold_store.py::free_bytes()`, `DRIVE_FLOOR_BYTES` — the existing space-floor convention (same 100 GB floor the worktree mover already uses).
- `lib/locations.py::Catalog` — the existing per-machine SQLite location catalog; no schema change (`kind`/`replacement_cost`/`tier` already exist).
- `lib/cold_store.py::Drive._save()` / `Drive.catalog` / `Drive.drive_catalog` — the existing "write local catalog, then mirror it onto the drive's own copy" pattern.
- `lib/cleanup_sweep.py::disposable_basetemp()`, `trim_pytest_temps()`, `_open_paths()`, `_last_write()` — the one named function the ticket points at, and the existing age/lsof-based sweep machinery, generalised rather than duplicated.
- `lib/node_modules_seed.py::npm_install()` — the one existing choke point every pipeline npm install already goes through (evidence_capture, build_type_measure, conflict_repair all call it; none pass their own `env`).
- `lib/evidence_capture.py::_with_build_folder()` — the one existing choke point for Xcode `-derivedDataPath`, used by both `capture_ios_simulator` and `capture_macos_app`.
- `lib/sandbox_orchestration.py::_launch()` — the one existing choke point that builds the env for every planner/executor model call (and therefore every Bash tool call they make).
- `lib/disk_ledger.py::du_kb()` — the existing bounded, timeout-safe size measurement (same one `disk_trim._get_size_kb` already uses), reused for catalog `size_raw`.
- ADR 0065's tier vocabulary (`disposable`/`costly`/`irreplaceable`) — already used as plain strings by `Drive.pack`'s `replacement_cost` parameter; npm/pip/SwiftPM/Xcode caches are its own listed "disposable" examples, so no new taxonomy is invented.

**Why this is the simplest sufficient shape:** one new module (`lib/build_cache_root.py`) holds the only genuinely new logic — "is the drive eligible for this root, right now" plus the one-time hot/cold speed verdict. Every integration point is either a one-line change to an existing function's default, or (for npm/the executor's env) a change inside a single already-shared choke point, so every existing caller is covered with no per-caller edits. Nothing is duplicated: the live build-cache roots are plain directories under `<drive>/build-cache/<name>`, a different sub-tree from `Drive.pack`'s `<kind>/<slug>/leftovers.tar.zst` archives, so the two mechanisms (archive idle leftovers vs. route live, mutating roots) stay cleanly separate and `reconcile()`'s existing orphan scan isn't confused by directories that aren't tar.zst.

**Where it spends/saves:** it trades a small amount of per-ticket-run latency (one 32 MiB benchmark write/read, cached for 7 days or until the drive's UUID changes — not on every call) for freeing the SSD of build churn, which is the whole point (north star 5: the Mini's SSD is the thing that goes to 260 MB free and drops off the network). No new daemon, no new schedule: it rides the existing nightly sweep and the existing per-ticket launch path.

**Phone-OS direction:** neutral — this is Mac-only disk plumbing, not reachable/linkable surface.

**More capable or more passive:** more capable — it's invisible infrastructure that keeps the pipeline (and therefore every ticket) running instead of silently falling off the network; nothing here reduces what Gil does himself.

**Which machine:** the Mac Mini, because that's where `config/cold-drive.json` names the drive as owned (`cold_store.drive_root()` already refuses to claim the drive from any other machine). On the MacBook or the box, every `root_for()` call resolves to the SSD default, exactly as today — this ticket changes nothing there.

---

## Decisions

A genuine ambiguity in the ticket's wording, worth the owner's call rather than a silent guess (two prior automated attempts failed with no specific feedback, which is consistent with this kind of scope ambiguity):

```markdown
## Decisions
<!-- marvin:decisions -->
### npm-cache-scope: Which "npm cache" does this ticket mean?
- [ ] A: npm's own package-tarball cache (`~/.npm/_cacache`, routed via the `npm_config_cache` env var) — what `disk_trim._trim_npm` already trims under disk pressure
- [ ] B: MARVIN's own node_modules clone-cache (`node_modules_seed.CACHE_ROOT`, `~/.cache/marvin/node_modules`) — the ticket-887 fix for npm-install churn
- [ ] C: Both
```

I'm proceeding with **A** as the working assumption (it's the literal "npm cache," and B already has its own disposable-cache handling via ADR 0065 + `node_modules_seed`'s own KEEP=3 pruning), but will not guess past this if Gil answers differently.

---

## Tests first

All new tests live in `lib/tests/test_build_cache_root.py` unless noted; they follow the existing `_no_real_cold_drive` autouse guard (conftest.py:81-87) so none touch the real drive — positive-path tests construct a fake drive root the same way `test_cold_drive_mover.py::_drive()` does (inject a `tmp_path` as root, inject `free`/`in_use`/`say` callables), never by faking `cold_drive.load_config`.

**Ticket's own misuse list:**
1. Drive unplugged (`cold_store.drive_root()` returns `None`, the default under the autouse guard) → `root_for()` returns the SSD default and calls `say(...)`; the caller's build still completes (e.g. `disposable_basetemp()` still yields a usable basetemp).
2. Drive locked / not mounted / wrong host → same as (1), reusing `drive_root()`'s own existing behaviour (regression test, since `root_for` must not re-implement this check).
3. Drive full (`free_bytes` stand-in returns less than `DRIVE_FLOOR_BYTES` plus the root's own floor) → falls back to SSD, logged, no attempt to create anything on the drive.
4. Two builds at once → two concurrent `root_for("pytest-basetemp", ...)` calls each get a non-colliding subpath (reuses `disposable_basetemp`'s existing `uuid4` suffix; test that `root_for` itself is safe to call concurrently — `mkdir(parents=True, exist_ok=True)` only, no shared mutable state beyond the catalog row).
5. A build killed mid-run (SIGKILL, no `finally` runs) → its leftover dir under the routed root is old and unopened; extend `trim_pytest_temps`'s generalised helper (see task 4) to prove it's removed the next sweep, and a dir still being written or held open by `lsof` is kept — same assertions as the existing `test_an_old_basetemp_a_process_has_open_stays` pattern, run against the drive-side root too.
6. Catalog + size: after a `root_for()` call, `locations.Catalog(...).get(id)` has the right `kind`, `tier`, `replacement_cost`, and a `size_raw` (via `disk_ledger.du_kb`, stubbed in the test). Nothing lands on the fake drive without a row: a directory dropped directly under `<drive>/build-cache/typo-name` (simulating "someone made it by hand") is reported as an orphan by `Drive.reconcile()`, never deleted.
7. TCC: no test needed beyond a static check — `build_cache_root.py` is `pathlib`/`os` only, no `subprocess` call to a shell utility for path resolution or directory creation (grep-style assertion, matching the existing "a grep test fails on a raw read" convention already used elsewhere in this repo for similar invariants).

**Misuse the section didn't spell out:**
8. Bad/malformed input: `root_for(name="", kind="bogus", ...)` raises `ValueError` rather than silently writing a garbage catalog row.
9. Huge: `disk_ledger.du_kb` times out or returns `"not measured (...)"` for an oversized cache → the catalog `put()` still succeeds with that string recorded, rather than crashing the caller (mirrors `disk_trim._get_size_kb`'s own `isinstance(kb, int)` guard).
10. Dependency failing: `locations.Catalog.put()` raising (SSD full while writing the sqlite row) is caught and logged, never raised past `root_for()` — a catalog write failure must not fail the build it's trying to route. Also: `cold_drive.diskutil_info`/`machine_profile.registry_id()` raising inside `drive_root()` is already handled there (regression test only).
11. Repeats/concurrency: two sequential `root_for()` calls for the same `name` on the catalog don't corrupt the row (SQLite `INSERT OR REPLACE`, already exercised by `locations.py`'s own semantics — a direct test against `Catalog.put` called twice from two connections).
12. Stale state: the cached benchmark verdict is tied to the drive's UUID (`cold_drive`'s own `info(uuid)` identity) and an age; a changed UUID (drive swapped) or an entry older than 7 days forces a re-measure rather than trusting the stale verdict.
13. A person's mistake: a folder dropped by hand under `<drive>/build-cache/` with a name matching no catalog id → `reconcile()` lists it, never deletes it (same test as #6, stated separately because it's the "person," not "orphan from our own code," case).

**The 10%-slower rule itself** (`lib/tests/test_build_cache_root.py`, benchmark section):
14. `_benchmark_ok()` returns `False` (keep hot caches on SSD) when the injected HDD throughput is more than 10% below the injected SSD throughput; `True` when equal, faster, or within 10% slower.
15. `cache_root()` (gated kind) honours that verdict: SSD when `False`, drive when `True` and the drive is otherwise eligible. `temp_root()` (ungated kind) ignores the verdict entirely and always prefers the drive when eligible.
16. The benchmark doesn't re-run on every call: a second `root_for()` call within the cache window makes zero additional writes to either root (asserted via a call-counting stand-in for the write function).

---

## Design

**New module `lib/build_cache_root.py`:**
- `root_for(name: str, kind: str, ssd_default: Path, *, replacement_cost: str = "disposable", say=None, drive=None) -> Path` — the one decision point. `kind` must be `"temp"` or `"cache"` (else `ValueError`). For `"temp"`: prefers `<drive_root()>/build-cache/<name>` whenever `drive_root()` isn't `None` and the floor check passes; else `ssd_default`. For `"cache"`: same, but gated by the cached `_benchmark_ok()` verdict. Always `mkdir(parents=True, exist_ok=True)`s the chosen path, writes/updates one row in the location catalog (via `cold_store.default_drive()` when the drive is in play, so the row mirrors onto the drive's own copy exactly like `Drive._save`; via a plain `locations.Catalog` when SSD-only), and calls `say(...)` (default: print to stderr, `cold_store.Store`/`Drive`'s own convention) exactly once per fallback.
- `current_path(name: str) -> Path | None` — reads the latest catalog row for `name` and returns its current `location`, or `None` if never recorded; used by `disk_trim` so the low-disk trim looks at wherever the cache actually is, not a hardcoded SSD path.
- `_benchmark_ok(drive_root, ssd_root, say=None) -> bool` — cached in `~/.claude/storage/build-cache-benchmark.json` (parallel to `locations.default_path`'s folder), keyed by the drive's UUID (via `cold_drive.diskutil_info`) and a 7-day age; writes/reads a 32 MiB sample to each root, timed, returns `True` unless the drive is more than 10% slower.

**Integration (all one-line-per-site):**
1. `lib/cleanup_sweep.py::disposable_basetemp()` — `owner_dir`'s root becomes `build_cache_root.root_for("pytest-basetemp", "temp", pytest_temp_roots()[0])` instead of `pytest_temp_roots()[0]` directly.
2. `lib/cleanup_sweep.py::trim_pytest_temps()` — extract the existing age/lsof loop body into a small helper parameterised by root list and name-regex, called once for the existing pytest roots and once more for `build_cache_root`'s "build-tmp" roots (covers a killed evidence-capture build's leftover dir, prefix `ios-evidence-`/`macos-evidence-`).
3. `lib/evidence_capture.py::_with_build_folder()` — `tempfile.mkdtemp(prefix=prefix, dir=str(build_cache_root.root_for("xcode-derived-data", "cache", Path(tempfile.gettempdir()))))`.
4. `lib/node_modules_seed.py` — `CACHE_ROOT` usage (`entry_path`/`store`'s `cache_root or CACHE_ROOT`) is not literally this ticket's "npm cache" per the Decision above, so **left untouched** unless Gil answers B or C.
5. `lib/node_modules_seed.py::npm_install()` — N/A for A; if B/C, add `kwargs.setdefault("env", {**os.environ, "npm_config_cache": str(build_cache_root.root_for(...))})`.
   For **A** (the working assumption): instead, inject `npm_config_cache` where real `npm install` subprocess calls happen — the one choke point is `sandbox_orchestration._launch()`'s `base` dict (item 6), which the executor's Bash tool calls inherit.
6. `lib/sandbox_orchestration.py::_launch()` — `base = dict(base if base is not None else os.environ)` gains one line: `base.setdefault(...)` for `TMPDIR`, `npm_config_cache`, `PIP_CACHE_DIR`, `UV_CACHE_DIR`, `HF_HOME`, each from `build_cache_root.root_for(<name>, "temp"|"cache", <real system default>)`. This is a plain dict copy already (not `os.environ` itself), so nothing process-wide is mutated.
7. `lib/cold_store.py::Drive.reconcile()` — extend the existing orphan scan to also walk `<root>/build-cache/*` top-level entries against the catalog's known ids, same "list, never delete" rule as the existing `*.tar.zst` orphan scan.
8. `lib/disk_trim.py::_trim_npm()` / `_trim_pip()` — look up `build_cache_root.current_path(...)` first, falling back to today's hardcoded path when no catalog row exists, so the existing low-disk trim stays correct regardless of where the cache currently lives.

---

## Task List

1. Write the tests in `lib/tests/test_build_cache_root.py` (items 1-16 above) against a not-yet-written `lib/build_cache_root.py` (red).
2. Implement `lib/build_cache_root.py`: `root_for()`, `current_path()`, `_benchmark_ok()`, catalog read/write via `cold_store.default_drive()` / `locations.Catalog`.
3. Wire `cleanup_sweep.disposable_basetemp()` to `root_for()`; extend `trim_pytest_temps()` (generalised helper) to also sweep the drive-side "build-tmp" roots; add the matching tests to `lib/tests/test_pytest_basetemp_hygiene.py` / `test_cleanup_sweep.py`.
4. Wire `evidence_capture._with_build_folder()`'s `tempfile.mkdtemp` to the routed "xcode-derived-data" root; extend `lib/tests/test_ios_evidence.py` / `test_macos_evidence.py` to assert the `-derivedDataPath` lands under the routed root (SSD-default and drive-eligible cases).
5. Wire `sandbox_orchestration._launch()`'s `base` dict to the routed `TMPDIR`/`npm_config_cache`/`PIP_CACHE_DIR`/`UV_CACHE_DIR`/`HF_HOME`; extend its existing launcher tests to assert these keys are present and point at the expected root in both the SSD-default and drive-eligible cases.
6. Extend `cold_store.Drive.reconcile()` for `build-cache/*` orphans; extend `lib/tests/test_cold_drive_mover.py` with the orphan case.
7. Point `disk_trim._trim_npm`/`_trim_pip` at `build_cache_root.current_path()`; extend `lib/tests/test_disk_triggers.py`/the disk-trim tests for the "cache has moved" case.
8. Post the Decision on the PR; if Gil answers B or C, add the `node_modules_seed.npm_install()` env injection (item 5 above) as a small follow-up commit before merge.