## North-star fit

Reuses, before adding anything:
- **Feature gate + tab-gating**: `features.seal_ingest` already exists end-to-end (`lib/instance.py:feature_enabled`, `dashboard/electron/main/instance.js` `KNOWN_ADDONS`, `AddonNotSetUp.jsx`'s `seal_ingest` entry). `PortfolioHubGate.jsx` is the exact pattern to copy for the new tab's gate — load `features`, show `AddonNotSetUp` if off, render the real view if on.
- **Data**: `lib/seal_beta_ingest.py`'s `summarize()` (and its `_stats()`/`_latest()`/`_median()` helpers) already produces almost everything the ticket needs (per-device, per-build, notes). I extend it, not replace it.
- **Health check**: `check_seal_beta_ingest()` in `lib/health_checks.py` already is the "last report seen" / "signed-out Messages" health check from this ticket's third bullet. I surface its existing result in the new tab; I do **not** rebuild it.
- **Cross-machine read**: the SSH-to-remote-and-parse-JSON pattern already exists twice (`lib/usage_report.py`'s `default_ssh`/`_peer_*`, `lib/health_checks.py`'s `_query_ollama_models_remote`/`check_model_availability`), using `machine_profile.remote_devices()`. I reuse that shape rather than inventing a new remote-read mechanism.
- **Electron↔Python boundary**: `dashboard/electron/main/usage_report.js` is the exact pattern for "Electron shells a Python CLI, caches the JSON for a TTL" — I copy that shape for a new `seal_beta.js`, rather than re-implementing cross-machine logic in JS.
- **Tab wiring**: `dashboard/src/lib/tabs.js` (`TABS`, `visibleTabs`) and `App.jsx`'s `activeTab === …` ladder are the existing, only way tabs are registered.
- **List/status row styling**: `AccountsCard.jsx` + `accounts_view.js` is the closest existing "row with severity dot + age + detail" pattern; I reuse its visual/severity vocabulary (red/yellow/green/unmonitored) rather than inventing new colors (consistent with `health_checks.py`'s `UNKNOWN` = never-green rule too).
- **Config write**: `instance.js`'s `setFeature` (read-modify-write instance JSON, `mkdirSync` if needed) is the pattern reused for writing the per-app manual override.

Nothing else new is added beyond: the dashboard-shaped JSON endpoint in Python, the small override config, and the UI itself — there's no existing "per-app health view" to reuse beyond these pieces, so this is the floor.

**Simplest sufficient approach**: "Apps" tab is a thin static list (currently one entry: Seal Speak) rendering one section component, not a generic plugin framework — a second app (Killer Sudoku) later means adding one array entry and one data adapter, no abstraction to build now.

**Resources**: no new background job, no new store, no new daemon — reads existing files, computed JSON is small, TTL-cached like `usage_report.js` (60s) so repeated tab focus doesn't re-shell Python or re-SSH every render.

**Capability vs passivity**: this gives Gil a private, at-a-glance view of real testers plus a freshness signal tuned to the app's own actual cadence instead of a guessed fixed number — strictly more legible state, no automation taken away from him (he still reads notes and decides what to do himself, per ADR 0024's "owner reads the note and adds context by hand if he wants").

**Machine**: runs in the existing dashboard process on whichever Mac it's opened on; data is read locally when that Mac is the ingest host (Mac Mini, ADR 0024 decision 2) and over SSH otherwise, exactly like `usage_report.js` already does for the Metrics tab.

## Decisions

None needed. The three real choices (where the view lives, which columns default, how amber is judged) are already answered and checked in the ticket. The only things left are implementation constants (amber multiplier, floor, override storage path, exact threshold wording) — I'm deciding those the same way `health_checks.py` already decides dozens of similar constants (`SEAL_BETA_STALE_MINUTES`, `CATALOG_YELLOW_AFTER_HOURS`, etc.) without a Decisions block, because they're judgment calls within an already-chosen strategy, not open design questions for the owner.

## Tests (write first)

No "How we'll try to break it" section exists on #408 itself (only #407 has one, already covered by its own PR). Applying the north-star adversarial checklist to this ticket's actual surface:

Python (`lib/tests/test_seal_beta_ingest.py`, reusing the `_isolate_seal_beta` fixture and `conv()`/`report()`/`drop()` helpers):
1. No reports ever ingested → `dashboard()` view returns a "no reports yet" shape, never crashes, amber severity is `unknown`/grey, not green.
2. `summary.json` missing/corrupt (truncated, not JSON) → degrades to "couldn't read", no crash, no false green.
3. `status.json` missing/corrupt → same degrade behavior, independent of summary.json's state.
4. Exactly-at-threshold boundaries: lag p95 == 2.0s (not flagged, since ADR says "above"), rating median == 4 with exactly 1 report (not flagged — needs ≥2 reports) vs exactly 2 reports (flagged), a device with exactly one `stuck` ending among many clean ones (flagged regardless of count).
5. Learned-gap baseline with too little history (0 or 1 distinct `sent_at` in the current stage) → `unknown`, never divides by zero, never "amber" from no data.
6. Learned-gap baseline with a degenerate burst (multiple reports at the identical timestamp, gap = 0) → doesn't collapse the threshold to 0 (floor applies).
7. Manual override: valid positive hours overrides the learned threshold and is reported as "overridden"; invalid override values (negative, zero, NaN, `"abc"`, `Infinity`) are rejected on write and ignored (fall back to learned) if found already written to `config.json` by hand.
8. `environment` field missing/null on some conversations (stage unknown) → excluded from the per-stage gap calc rather than crashing or silently joining the wrong stage.
9. Hundreds of conversations across many devices/builds in one summary → `dashboard()` still returns promptly and with correct aggregate counts (reuses existing "one file holding hundreds of conversations" style test from #407).
10. Re-running `dashboard()` twice against unchanged files is a no-op / returns identical output (idempotent read, no side effects on reads).
11. `find_reports`-style permission scenario: the ingest job's own `status.json` reports a permission error (Full Disk Access revoked) → the dashboard view surfaces that as red with the existing fix text, not as "no reports yet".
12. Not the local ingest host and no reachable remote (simulated unreachable SSH) → view reports "couldn't reach" rather than stale data presented as current.

JS — `dashboard/test/seal_beta_view.test.js` (pure shaping/threshold logic, mirroring `accounts_view.test.js`):
13. Empty/null summary → default/empty table shape, no throw.
14. A tester note containing `<script>`/HTML/markdown-link syntax → shaping never produces anything a renderer would execute; combined with the component test below, confirms it renders as inert text (adversarial input from a semi-trusted third party, even though the view is private).
15. Extremely long note text / extreme numeric outliers (huge `minutes`, negative numbers from a malformed report that still passed Python validation) → shaping clamps/doesn't throw, column values render as "-"/sane text rather than breaking layout math.
16. "Default columns" vs "More" column set never silently drops a field the ticket requires in "More" (table-driven test against the literal column list from the ticket).

`dashboard/test/seal_beta.test.js` (electron main, mirrors `usage_report.js`'s own test style):
17. Python CLI exits nonzero / emits non-JSON stdout → cached last-good value (or null) returned with an error string, never throws into the IPC handler.
18. Cache TTL respected: two calls inside the window reuse one Python invocation; a call after TTL expiry re-invokes.
19. `setOverride` with a non-finite/negative value is rejected before ever shelling out to Python.
20. Concurrent `view()` calls while one is already in flight share the one in-flight promise (mirrors `usage_report.js`'s `inflight` dedup), rather than double-shelling.

`dashboard/test/apps_tab_gate.test.jsx` (mirrors `addon_not_set_up.test.jsx`):
21. `features.seal_ingest === false` → renders `AddonNotSetUp`, not the table; `instance.features()` throwing (IPC failure) → same gated fallback, not a crash.
22. Enabling the addon from the gate immediately swaps to the real view without a manual reload (mirrors `PortfolioHubGate`'s `onEnable` flow).

`dashboard/test/seal_beta_card.test.jsx` / table component test:
23. "More" toggle reveal/hide persists across a simulated data refresh (re-render with new props) without resetting — a person's expectation, not just initial render.
24. Re-rendering with identical data twice doesn't duplicate rows (keyed correctly by device/build).
25. A note field containing `<img onerror=...>`-style text renders as plain text in the DOM (no `dangerouslySetInnerHTML`, confirming #14 end-to-end).

## Task List

1. **`lib/seal_beta_ingest.py`**: add `last_report_at` to `_stats()` (reuse existing `_latest()`), add `problems_flagged(stats)` implementing ADR 0024's thresholds (lag p95 > 2.0s; any `stuck` ending; median rating ≤ 4 from ≥2 reports — using the existing `reports` field), add `learned_amber(records, now, override_hours=None)` (per-stage median gap from consecutive distinct `sent_at` values, floor + multiplier constants, `unknown` below a minimum sample size), add `read_override(store)`/`write_override(store, hours)` (validated, atomic via existing `_write_json`), add a `dashboard(store=None, now=None)` function assembling `{summary, status, amber, override}`, and a `remote_dashboard()` helper that SSHes to each `machine_profile.remote_devices()` entry (reusing the existing SSH-options style from `health_checks.py`) when this machine isn't the ingest host (`SEAL_BETA_PLIST` not installed locally).
2. **CLI**: add `dashboard` and `set-override <hours|null>` subcommands to `seal_beta_ingest.py`'s `main()`, printing JSON.
3. **Python tests**: write items 1–12 above in `lib/tests/test_seal_beta_ingest.py` before writing the functions they test.
4. **`dashboard/electron/main/seal_beta.js`** (new, mirrors `usage_report.js`): `getSealBetaView()` (TTL-cached `execFile` of the `dashboard` subcommand) and `setSealBetaOverride(hours)` (validates, then `execFile`s `set-override`).
5. **JS tests**: write item 17–20 above for `seal_beta.js` before implementing it.
6. **`dashboard/electron/main/index.js`**: register `ipcMain.handle('sealBeta:view', …)` and `ipcMain.handle('sealBeta:setOverride', …)`.
7. **`dashboard/electron/preload/index.js`**: add the `sealBeta: { view, setOverride }` bridge entry.
8. **`dashboard/src/lib/seal_beta_view.js`** (new): pure shaping — `DEFAULT_COLUMNS`/`ALL_COLUMNS`, `deviceRows(summary)`, `buildRows(summary)`, column formatting helpers (no HTML construction — plain strings only).
9. **JS view-logic tests**: write items 13–16 above before `seal_beta_view.js`.
10. **`dashboard/src/components/AppsTab.jsx`** (new): static one-entry app list (Seal Speak only), renders `SealSpeakSection`.
11. **`dashboard/src/components/SealSpeakSection.jsx`** (new): fetches `window.api.sealBeta.view()` + the existing `seal:beta-ingest` entry from `window.api.health.status()`; renders the device table (grouped by device, build sub-rows) and the build table, both using `seal_beta_view.js`'s shaping and the default/"More" column toggle; renders the private notes list with a clear "never goes to GitHub" label; renders the learned-amber badge and a manual-override control calling `setOverride`.
12. **`dashboard/src/components/AppsTabGate.jsx`** (new, copies `PortfolioHubGate.jsx`'s shape exactly, keyed to `features.seal_ingest`).
13. **Component tests**: write items 21–25 above before/alongside 10–12.
14. **`dashboard/src/lib/tabs.js`**: add `{ id: 'apps', label: 'Apps' }` to `TABS`.
15. **`dashboard/src/App.jsx`**: import `AppsTabGate`, add the `activeTab === 'apps'` branch.
16. Run the full Python suite and the full dashboard suite; confirm nothing else regressed (per CLAUDE.md's full-suite-before-hand-merge rule, even though this goes through the normal pipeline/PR path, not a hand-merge).