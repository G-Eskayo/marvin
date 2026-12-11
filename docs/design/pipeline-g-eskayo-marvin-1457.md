## North-star fit

**Reuses before adding anything new:**
- `lib/locations.py` `Catalog` (already the full location-catalog read/write API — `all()`, `get()`, `copy_to()`, `merge_from()`) for every "what's on MARVIN-Cold" query. No second catalog, no new storage format.
- `lib/cold_store.py` `Drive.restore()` (already copy→verify→unpack, already checksum-gated) for the Restore action, and `Drive.reconcile()` (already catalog-vs-drive comparison) for the "catalog disagrees with the drive" misuse case — no new verify/compare logic.
- `lib/cold_drive.py` `check()` (already the Health "Cold drive: connected, X TB free" card, with its red/yellow/green thresholds `RED_UNDER_BYTES`/`YELLOW_UNDER_FRACTION`) for drive-connectivity state — the Storage view reads the same probe, never a second one.
- `lib/dispatch_concurrency.py` `load()["guards"]["min_disk_gb"]` and `.machine_slots` (already the one place the "dispatch guard" lives) — no new config field for "the dispatch guard"; see the second-slot note below.
- The Health tab's existing sub-view pattern in `dashboard/src/components/HealthDashboard.jsx` (the `view` state + `[id, label]` button bar at line 276, conditional render at line 288) — a new `storage` entry in that list and one more `view === 'storage' ? <StoragePanel/>` branch, not a new top-level tab (`dashboard/src/lib/tabs.js` stays untouched) and not a new navigation concept.
- `dashboard/electron/main/index.js`'s existing `AGENTS_PYTHON` + `execFileAsync` convention (e.g. `docs:build` → `tidy_agent.py`, `health:rebuildGraph` → a script) for a new `storage:status`/`storage:restore`/`storage:pin` handler set that shells into a small new Python entry point — the same shape every other dashboard data source already uses, not a new IPC architecture.
- `dashboard/src/components/DiskCategoriesPanel.jsx`'s icon+text+colour convention (`🔄 Regenerable` / `📌 Keep`, never colour alone) as the accessibility precedent to copy for "on MARVIN-Cold" / tier badges — note: that component itself is dead code (no preload entry, no ipcMain handler, no `lib/disk_categories.py` — ticket #130 was never wired), so it's reused only as a *pattern*, not as a dependency.
- `lib/tests/conftest.py`'s `_no_real_cold_drive` autouse fixture (blanks `cold_drive.load_config`) already keeps every new test off the real drive; no new test infrastructure needed.

**Why simplest sufficient:** no new tab, no new state-sync mechanism, no new on-disk format, no new verify logic. The only genuinely new code is (a) a thin read-only "storage status" assembler in `lib/`, (b) two small mutating additions to `cold_store.Drive` (`set_pinned`, and making `restore` pin-aware), (c) a drive-resident `_WHERE-THINGS-ARE.md` writer, and (d) the dashboard wiring to show it.

**Resource cost:** the view reads a local SQLite file and calls `diskutil`/`df` (already-cached, probe-trust-windowed) — no network calls, no new background job, no new sync. The drive-resident doc is rewritten only on catalog changes (pack/restore/pin/reconcile), using the same atomic tmp+rename pattern already used throughout `cold_store.py`. Token cost: a local `rg`/file read, not model-side work.

**Phone-OS direction:** low relevance directly, but it keeps Gil able to see and act on his own storage from the dashboard instead of SSH + `marvin-cold drive list` on the Mini — one more thing that doesn't require being at a terminal.

**User capability:** this is squarely informational/control surface — it doesn't do anything *for* Gil he couldn't do with `marvin-cold drive list`/`restore`/manual catalog inspection; it makes those capabilities visible and actionable without SSH. More capable, not more passive — matches the ticket's own purpose line ("he should see where everything went without asking").

### Terminology check against the code
The ticket's "the dispatch guard and the second-slot threshold" are **one and the same value**, not two: `config/dispatch.json` `guards.min_disk_gb` (default 15 GB, read by `dispatch_concurrency.can_start_another`). When `parallel` is off, the guard isn't even checked (slot 1 always runs); it only ever blocks opening a 2nd/3rd slot while slot 1 is already running — which is exactly what marvin#1437's "16 GiB free against a 15 GiB guard... only one ticket at a time" describes. The plan below shows this as one number (the guard), annotated with whether the machine's configured `machine_slots` would allow more than one slot right now.

---

## Tests first (write these before the code they test)

**From "How we'll try to break it":**
1. Empty catalog (`Catalog.all()` returns `[]`) → the status assembler returns a valid empty-but-well-formed snapshot, not `None`/an exception; the panel renders an empty state, never a blank page.
2. Missing/unplugged drive (`cold_drive.drive_root()` is `None`) → snapshot still includes SSD free space, dispatch guard and the *local* catalog (items are known even though unreachable); drive-only sections show "not connected," not an error.
3. Catalog disagrees with the drive's own copy (`Drive.drive_catalog` has a record `Drive.catalog` lacks, or vice versa, or a `tier` mismatch) → shown as a plain "N items differ from the drive's record" notice (new read-only compare, no mutation), not silently ignored and not a crash.
4. 10,000-item catalog → the grouped-by-kind/project query and the panel's render both stay fast; assert on query shape (one grouped SQL/Python pass, O(items) not O(items²)) and that the UI renders groups, not 10,000 rows, by default.
5. Restore on an item whose drive archive fails its checksum → `ColdError(VERIFY_FAILED)` surfaces as a refusal with the reason; `tier` stays `hdd`, record is unchanged (reuses `Drive.restore`'s existing checksum gate — a regression test, not new behavior, but exercised through the new IPC path too).
6. Pin on an item currently on the HDD (`tier == "hdd"`) → restore runs first (reuses `Drive.restore`), *then* `pinned` is set; if restore fails, pin is refused and `pinned` stays unset (no partial state).
7. Pin on an item already on the SSD → `pinned` is set directly, no restore call.
8. Unpin → no side effect beyond clearing the flag (doesn't force a move either way).
9. WCAG AA / colour-never-alone: every "on MARVIN-Cold" / tier badge and every red/yellow/green state in the new panel carries a text label or icon, not colour alone (dashboard test asserting the rendered badge has accessible text, following the existing `CategoryRow`/`GrowthBadge` icon+text convention).

**Misuse the ticket's list didn't name, added per the project's test standard:**
10. Bad/malformed input to the new IPC calls: a non-string/empty `item_id` to `storage:restore`/`storage:pin` is refused with a clear error, never a Python traceback surfacing raw in the UI.
11. Huge catalog row (a record with absurd `size_raw`/`size_stored`, e.g. negative or non-numeric from a hand-edited sqlite row) → formatting doesn't throw; shown as "unknown size" rather than crashing the panel.
12. Each dependency failing: `dispatch_concurrency.load()` unreadable/corrupt (per its own documented "an unreadable guard must not stall dispatch" contract) → the guard line shows "unknown," not a crash; `cold_drive.check()` returning `None` (machine doesn't own a cold drive) → the view omits drive-specific sections instead of erroring.
13. Repeats/concurrency: two `storage:pin` or `storage:restore` calls on the same item at once → the existing `Drive.mover_lock()` (one mover at a time) serializes them; the second either waits or is told the first is in flight, never double-restores or corrupts the record.
14. Wrong permissions/machine: `storage:restore`/`storage:pin` invoked on a machine that isn't the drive's owner (`cold_drive.drive_root()` returns `None` because `config.get("host") != here`) → refused with "run this on <owning machine>," never attempts a local mutation against a catalog record from another machine.
15. Stale state: the dashboard's cached snapshot is older than the catalog on disk (e.g. another process just packed/restored something) → a refresh re-reads the sqlite file fresh each call (sqlite itself, not an in-memory copy) rather than serving a stale cached read.
16. A person's mistake: restoring an item whose origin path no longer exists / was deleted out from under the catalog (dir removed by hand) → `Drive.restore` already `mkdir -p`s the destination, so this should succeed; but restoring into a path that *now* holds unrelated files with colliding names is refused by the existing `tarfile` extraction's `safe()` filter (already in `Drive.restore`) — add a regression test that this path is exercised through the new UI action, not just the existing cold_store unit tests.
17. Unicode/space-filled item ids and project/kind names in the grouped view → grouping and the drive-resident `_WHERE-THINGS-ARE.md` render correctly, no path or markdown injection.

## Decisions

<!-- marvin:decisions -->
### where: Where does the Storage view live in the dashboard?
- [ ] A: A new sub-view inside the existing Health tab (reuses `HealthDashboard.jsx`'s `view` button-bar pattern at line 276 — recommended: zero new navigation, consistent with how Loops/Agents/Readiness/Reviews already work as Health sub-views)
- [ ] B: A new top-level tab in `dashboard/src/lib/tabs.js`, beside Docs/Health

### default-grouping: What should the Storage view group by when first opened?
- [ ] A: By kind (worktree, build-cache, model, simulator, archive, log, transcript, backup) — recommended, matches the location catalog's own primary classification (plan §2) and keeps the top-level list to ~8 rows regardless of item count
- [ ] B: By project
- [ ] C: By machine

### remote-actions: Restore/Pin from a machine that doesn't own the cold drive
- [ ] A: Disable Restore/Pin in the UI when viewed from a non-owning machine, with a note naming the owning machine — recommended: no new remote-dispatch plumbing, matches today's reality that the drive mover only runs where `cold_drive.drive_root()` resolves
- [ ] B: Build a remote-dispatch path now (ssh to the owning machine, same pattern as `dispatch_concurrency.credit_ready_remote`/`slots_in_use_remote`), so Restore/Pin work from any machine immediately

## Task List

1. **`lib/locations.py`**: add a pure, dependency-free grouping helper, e.g. `grouped_summary(records: list[dict]) -> dict` — groups by `kind` then `project`, with `count`, `size_raw`, `size_stored`, oldest `stored_at`, newest `verified_at` per group, and the raw item list capped/paginated for drill-down. Test first (empty list, 10k synthetic records, unicode project/kind names, malformed/negative sizes).
2. **`lib/cold_store.py` `Drive`**: add `set_pinned(item_id: bool) -> dict` — looks up the record (`self._record`), if `tier == "hdd"` calls `self.restore(item_id)` first (reuse, not reimplement), then updates `pinned` via `self._save`. Add `compare_catalogs() -> dict` (read-only: `{"only_local": [...], "only_drive": [...], "differ": [...]}` by diffing `self.catalog.all()` against `self.drive_catalog.all()`) for the "catalog disagrees with the drive" display case, reusable by `reconcile()` too if it cleanly fits without forcing a refactor. Tests first per items 5–8, 13, 16 above.
3. **New `lib/storage_view.py`** (thin assembler, the one new module): `snapshot(machine=None)` returns the JSON the dashboard needs — local catalog grouped summary (via step 1), cold-drive health (`cold_drive.check()`), dispatch guard + machine_slots (`dispatch_concurrency.load()`), and `compare_catalogs()` result when the drive is connected. Every dependency call wrapped so an unreadable/missing one degrades to "unknown"/omitted, never an exception (tests 2, 4, 12). A small CLI (`if __name__ == "__main__":`) prints it as JSON, following `dispatch_concurrency.py`'s `_cli` pattern, for the dashboard to exec.
4. **Drive-resident master doc**: add `write_where_things_are(drive: Drive) -> None` (in `lib/storage_view.py` or `cold_store.py`, co-located with `Drive`) that renders a small Markdown summary (by kind/project, sizes, stored/verified dates) and writes it atomically to `<drive.root>/_WHERE-THINGS-ARE.md` using the existing tmp+rename pattern (`Catalog.copy_to`'s approach). Call it at the end of `Drive.pack`, `Drive.restore`, `set_pinned`, and `Drive.reconcile` (same places the catalog itself is already saved), so it never goes stale. Test with a temp dir standing in for the drive (never the real mount, per the autouse fixture).
5. **`dashboard/electron/main/index.js` / a new `storage.js` main module**: `ipcMain.handle('storage:status', ...)` execs `AGENTS_PYTHON` against the new CLI from step 3; `ipcMain.handle('storage:restore', (_, itemId) => ...)` and `ipcMain.handle('storage:pin', (_, itemId, on) => ...)` validate `itemId` (test 10) and exec the corresponding `cold_store.py` CLI addition (extend its `dsub` subparsers with `pin`/`unpin`, next to the existing `restore`). Map `ColdError` exit codes to user-facing refusal messages, never a raw traceback (test 5, 14).
6. **`dashboard/electron/preload/index.js`**: add a `storage` namespace (`status`, `restore`, `pin`) beside the existing `health`/`docs` namespaces, same shape.
7. **`dashboard/src/components/HealthDashboard.jsx`**: add `['storage', 'Storage']` to the view button list (line 276) and `view === 'storage' ? <StoragePanel/> : ...` (per Decision `where`, assuming A).
8. **New `dashboard/src/components/StoragePanel.jsx`**: per-machine SSD free vs. the dispatch guard (one number, annotated with "second slot open/blocked" per the terminology-check above), cold-drive health card (reusing the same red/yellow/green + icon/text convention as the rest of Health, never colour alone — test 9), grouped-by-kind-or-project table (per Decision `default-grouping`) with Restore/Pin buttons per row/group, and an explicit empty state when the catalog is empty or the drive is unreachable (tests 1, 2, 3).
9. **"On MARVIN-Cold" labels elsewhere**: in `dashboard/electron/main/docs_service.js` `repos()`, cross-reference each project's local path against the catalog (via the step-3 snapshot) and add a `coldLocation: boolean` field; render the label in `DocsExplorer.jsx`'s repo list rows next to the existing status/board badges, following the same icon+text convention.
10. Full test suite (Python `pytest lib/tests/` and the dashboard's `vitest`) run clean; `marvin-show` used to pin screenshots of the new Storage panel (both the grouped view and an empty/disconnected state) to the PR per the screenshot rule.