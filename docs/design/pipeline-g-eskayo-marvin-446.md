Now I have everything needed. Here is the plan.

## North-star fit

**Reuses before adding anything new:**
- `lib/disk_ledger.py`'s `complement()` (line 130) and `du_many()` (line 98) — the existing "largest-non-nested-remainder" and "one batched `du` call" primitives — for the new `sync_repo` part and the one new batched measurement pass.
- The already-computed `categories["worktrees"]` and `categories["models"]` values inside `run_daily_ledger()` (line 429) are reused verbatim for the "Pipeline worktrees + clones" part and the "borrowed" models line — **zero extra `du` cost** for two of the ten parts.
- `lib/disk_categories.py`'s `read_ledger()`, `_parse_date()`, and its `CATEGORY_INFO`/`summary()` shape (lines 106–251) — the exact precedent ("Phase 2 of ticket #130": richer shape derived from the ledger, no new storage) — mirrored for the new MARVIN-breakdown read side instead of re-deriving a growth/trend pattern.
- `lib/cleanup_sweep.py`'s and `lib/code_sync.py`'s existing dated markdown logs (`mr-pipeline-sweep.md`, `sync-log.md`, both already written as `## <ISO timestamp> ...` sections) are the "who moved it" evidence — no new logging, no new job, just a parser over logs that already exist.
- The `LoopsPanel`/`LoopsView` and `PrImages`/`MrDetail` split already used in the dashboard (data-fetching wrapper vs. pure, props-driven view) is reused for the new panel so it stays testable with `renderToStaticMarkup`, same as the rest of `dashboard/test/*.test.jsx`.
- `dashboard/scripts/gate_low_disk_evidence.mjs`'s real-app-against-sandboxed-HOME Playwright screenshot pattern is reused for the PR's required screenshots instead of hand-typed mockups.
- `dashboard/electron/main/health.js` + `registerHealthHandlers()` + preload's `health:` namespace is the template for the new `disk:` IPC handlers.

**Why simplest sufficient:** No new job, no new store, no new database (ADR 0066 explicitly isn't wired yet and the rewritten ticket no longer depends on it). One extra `du_many` batch per nightly sweep, stored as one new key on the existing ledger entry. The "who moved it" feature reuses logs that already exist rather than adding new instrumentation to every job that touches disk.

**Where it spends/saves:** Spends: one additional batched `du` pass (≈8 new paths, all small — code/venv/node_modules/graphify/transcripts/chroma/outbox/sync_repo — none require per-file walks of `~/Library` the way the existing machine-wide categories do). Saves: reuses two already-measured categories outright, and reuses two existing log files for attribution instead of adding write-side instrumentation anywhere.

**Important gap found, not invented by me:** `dashboard/src/components/DiskCategoriesPanel.jsx` and `window.api.disk.categories` (ticket #130, phase 2) were **built but never wired** — not imported by any parent view, and `disk` doesn't exist in `dashboard/electron/preload/index.js` or any `electron/main/*.js`. `docs/ticket-130-implementation.md` says so explicitly ("Wire dashboard Electron API — not included here"). Since #446's owner-decided placement is "beside the existing disk panel," that panel has to actually exist first. I'm treating finishing that wiring as a necessary prerequisite of this ticket, not a design choice — no Decisions section needed, the owner already answered placement and the models question in #1293.

**More capable, not more passive:** Gil gets to see disk growth before it's a crisis and *which process* caused a jump, without manually diffing `du` output across two Macs by hand — directly serving north star 1's "growth is visible before it becomes a problem."

**No Decisions section.** Placement and the models question were both resolved by the owner in #1293 and folded into the ticket text already. Nothing else here is a judgment call for the owner — remaining choices (part measurement method, attribution source files, IPC shape) are implementation details I can make and justify from existing code, not open design options.

---

## Tests first (one per break-it case, plus standard misuse)

**From "How we'll try to break it":**
1. A day missing from the ledger for a device → trend output has a gap (`None`/absent point) for that date, never a fake `0`.
2. A part that shrinks (cleanup, cold store) → rendered/reported as a negative delta, and `day_attribution` is still attempted (shrink is not treated as "nothing happened").
3. A jump with no matching log entry that day → `day_attribution` returns `unattributed`, even when a plausible-looking job ran that day for an unrelated reason (must not pin to "nearest job").

**Acceptance criteria, direct:**
4. `measure_marvin_breakdown()` totals for each part match the injected-fixture `du` sum within rounding (mirrors existing `test_disk_ledger.py` 5%-tolerance convention).
5. `models` never appears inside `marvin.parts`/`marvin_kb` total — only under `borrowed`.
6. `part_folders(device, "node_modules")` / `part_folders(device, "worktrees_clones")` return the immediate child folders with sizes (drill-down).
7. `day_attribution` on a day with a matching `mr-pipeline-sweep.md` "Removed worktree" entry returns that job/detail; on a day with a matching `sync-log.md` push entry for `sync_repo` returns that job.
8. Both devices' entries (merged into the one shared `disk-ledger.jsonl` by `~/.claude` sync) are returned separately and correctly attributed to the right machine.

**Standard misuse, not already in the ticket's list:**
9. Empty/missing `disk-ledger.jsonl` → totals/trend/folders all return empty/None shapes, never raise.
10. Malformed JSON line in the ledger → skipped, rest of the file still parses (mirrors existing `read_ledger`/`append_entry` tolerance).
11. Huge ledger (e.g. 400+ days across 2 devices) → `trend(days=30)` stays O(recent window), not O(whole file) blowing up the IPC call.
12. `du`/`git ls-files` subprocess failing or timing out for one of the new part paths → that part reports "not measured (...)" (reusing `du_many`'s existing contract), never crashes `run_daily_ledger()`.
13. `mr-pipeline-sweep.md` or `sync-log.md` missing entirely, or containing a malformed/truncated `##` section → `day_attribution` degrades to `unattributed`, never throws.
14. Re-running the nightly sweep twice the same day (existing idempotence contract) → `marvin` key on the entry is replaced, not duplicated or appended twice.
15. Concurrent sweep runs (existing single-flight `flock`) → still single-flight; no new lock needed, but a test proves the new `marvin` measurement participates inside the same locked section, not a bypass.
16. Permissions: a part path that's TCC-protected (e.g. `~/.claude` mid-probe) → reported `not measured (protected)`, reusing the existing probe-first contract, never blocks the whole sweep.
17. Wrong/garbled device id requested from the UI (typo, stale cached id) → `totals`/`trend` for an unknown device return empty, not another device's data.
18. A person clicking a day's step for a part that has *no* ledger history yet (first day ever) → UI shows no trend/no attribution gracefully, not a crash.
19. Electron IPC: python script non-zero exit or non-JSON stdout → `disk.js` handler surfaces an error object the panel can render (same contract `DiskCategoriesPanel`'s existing `catch`/`setError` already expects), never an unhandled rejection.
20. Dashboard narrow width (acceptance criterion: screenshots at narrow width) → component test asserts the view doesn't depend on a fixed-width layout assumption (e.g. chart labels/legend wrap, no horizontal-scroll-only data).

---

## Task List

1. `lib/disk_ledger.py`: add `_find_dirs_named(root, name)` (small helper, same pruning-walk shape as `complement()`) to locate `node_modules` directories under `~/.agents` without descending into matches.
2. `lib/disk_ledger.py`: add `code_tracked_kb(repo_root)` — sum of `git ls-files` byte sizes in `~/.agents`, converted to KB (precise "tracked files," not a `du` approximation).
3. `lib/disk_ledger.py`: add `measure_marvin_breakdown(categories, du_batch=None) -> (parts: dict[str,int], folders: dict[str, dict[str,int]])` — one batched `du_many` call for `venv`, `node_modules` dirs, `graphify-out`, `~/.claude/projects` (transcripts), `~/.claude/chroma`, `~/.claude/logs` (outbox), plus `complement(~/.claude, {projects, chroma, logs})` + `~/.claude-sync.git` for `sync_repo`; reuses `categories["worktrees"]` and `categories["models"]` already measured by the caller instead of re-measuring.
4. `lib/disk_ledger.py`: wire `measure_marvin_breakdown()` into `run_daily_ledger()`, storing `entry["marvin"] = {"parts": {...}, "folders": {...}, "borrowed": {"models": categories["models"]}}` via `append_entry`'s existing `extra` kwarg (same-day overwrite semantics already in place — no new idempotence logic needed).
5. `lib/tests/test_disk_ledger.py`: add tests 4, 5, 9, 10, 12, 14, 15, 16 above.
6. New `lib/marvin_size.py` (read side, mirrors `disk_categories.py`'s role): `PART_INFO` (label, tier from ADR 0065: disposable/costly/irreplaceable, description) per part; `totals(device_id)`; `trend(device_id, days=30)` (gap-preserving); `part_folders(device_id, part)`; add a small `if __name__ == "__main__":` CLI (summary/trend/folders sub-commands dumping JSON), matching `disk_ledger.py`'s own CLI convention.
7. New `lib/marvin_size_attribution.py`: a shared `_dated_sections(path)` parser for the `## <ISO timestamp> ...` format common to `mr-pipeline-sweep.md` and `sync-log.md`; `day_attribution(part, date, device=None)` mapping each part to its real candidate source file(s) and keyword patterns (worktrees_clones → "Removed worktree"/"clone" lines; transcripts → "Compressed … cold transcript(s)"; sync_repo → code_sync push/pull entries; borrowed models → cold-drive mover "moved: … .ollama" lines), returning `{"job": ..., "detail": ...}` or `{"unattributed": True}` — never guesses when a day has no matching entry.
8. `lib/tests/test_marvin_size.py` and `lib/tests/test_marvin_size_attribution.py`: tests 1, 2, 3, 6, 7, 8, 11, 13, 17, 18 above.
9. `dashboard/electron/main/disk.js` (new, modeled on `health.js`): thin wrappers calling the venv python (`marvin_size.py`, `disk_categories.py`, `marvin_size_attribution.py`) via `execFileAsync`, parsing JSON, mapping failures to `{error}`.
10. `dashboard/electron/main/index.js`: add `registerDiskHandlers()` (finishes the never-wired `disk:categories`, plus new `disk:marvinTotals`, `disk:marvinTrend`, `disk:marvinFolders`, `disk:marvinAttribution`), called alongside `registerHealthHandlers()`.
11. `dashboard/electron/preload/index.js`: add the `disk: { categories, marvinTotals, marvinTrend, marvinFolders, marvinAttribution }` namespace.
12. `dashboard/test/`: handler tests for `disk.js` covering test 19 (non-zero exit / bad JSON → error object).
13. `dashboard/src/components/DiskCategoriesPanel.jsx`: mount it from `HealthDashboard.jsx`'s `checks` view (finishing #130's orphaned wiring), reusing `machineNames()`/`readNetworkRegistry()` (via a small IPC passthrough, same pattern `ReachRow`/`AccountsPanel` already use) to get both device ids/labels instead of a single hardcoded `device` prop.
14. New `dashboard/src/components/MarvinSizePanel.jsx`, split per the `LoopsPanel`/`LoopsView` convention: a pure `MarvinSizeView` (props: totals, trend, folders-by-part, attribution-by-day, borrowed) rendering both Macs' totals + 30-day trend (recharts `LineChart`, reusing the existing dependency and gap-preserving data per test 1) + drill-down (part → folders, clicking a day's step → attribution or "unattributed") + tier badge per part (ADR 0065 vocabulary, reusing `disposable`/`costly` strings already used in `disk_reclaim.py`); a thin default-exported wrapper doing the `window.api.disk.*` calls. Mounted beside `DiskCategoriesPanel` in `HealthDashboard.jsx`'s checks view.
15. `dashboard/test/marvin_size_panel.test.jsx`: `renderToStaticMarkup` tests for the pure view covering tests 1, 2, 3, 6, 7, 20 (narrow-width-safe layout), plus the mounting assertion (`HealthDashboard.jsx` source contains the new panel) matching the `loops_panel.test.jsx` convention.
16. Before writing chart code for the trend/bar visuals: consult the `dataviz` skill for palette/accessibility guidance (new category colors for the MARVIN parts, consistent with existing `COLORS` map in `DiskCategoriesPanel.jsx`).
17. `cleanup_sweep.py`/ADR 0056 doc touch-up: none required — confirm (test, not prose) that `run_daily_ledger()`'s existing single-flight lock already covers the new measurement (test 15), no changes to `cleanup_sweep.py` itself needed.
18. New `dashboard/scripts/marvin_size_evidence.mjs` (modeled on `gate_low_disk_evidence.mjs`): launches the real app against a sandboxed `HOME` pre-seeded with a synthetic 30-day, 2-device `disk-ledger.jsonl` plus `mr-pipeline-sweep.md`/`sync-log.md` fixtures, screenshots the Health tab's disk section at normal and narrow dashboard widths.
19. Run the evidence script, attach the resulting screenshots to the PR via `marvin-show`.
20. Update ADR 0056 with a short "Future" note documenting the new `marvin` ledger-entry key (append, don't rewrite the ADR's decision).