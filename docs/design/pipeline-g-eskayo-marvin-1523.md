## North-star fit

**Reuses before adding anything new:**
- `lib/device_status.py:_row()`/`device_statuses()` (lines 33-43, 71-136) — the existing `idle`/`busy`/`unreachable` + `task`/`startedAt` contract. No new state enum, no frontend change: `DeviceColumns.jsx:describeDevice()` (line 7) and `formatElapsed()` already render "busy + elapsed" for any row with `state:"busy"`. The fix only has to make the box's row *earn* that state when a VM build is really running.
- `lib/box_build.py:active_tickets()` (line 756) / `running()` (line 158) — already dedupes by `(repo, ticket)` and already reaps dead-pid records (`test_running_reaps_records_of_dead_runners`, line 144), so the "pid died" break-case is already solved one layer down.
- `lib/device_status.py:_default_box_tickets()` (line 52, added by #1486) — already builds the ticket rows; this adds one field, doesn't replace it.
- `dashboard/electron/main/index.js:106`'s `MARVIN_MR_FIXTURE` convention (fixed JSON file via env var, read with `readFileSync`, bypassing the real subprocess) — applied to `devices.js`'s already-injectable `run` parameter.
- `dashboard/scripts/gate_low_disk_evidence.mjs` + `src/lib/cdp_capture.js:freePort` + `src/lib/screenshot_capture.js:captureLaunchEnv` — the established "sandbox HOME, fixture env var, real Electron, CDP screenshot" pattern.
- `dashboard/test/activity.test.js`'s `mkdtempSync`/`writeFileSync` convention for exercising a real file-read path in a vitest test, instead of mocking it away.

**Why this is the simplest sufficient approach:** the bug is that a box build is real, locally-provable activity (`box_build.active_tickets()`) that the row's `state` field never saw, because `_default_box_tickets()` only ever *appended* to `tickets`, never touched `state`. The fix is one `if row["state"] == "idle"` branch in `device_statuses()` — no new numeric "box slots" field next to the existing `slotsUsed`/`slotsTotal` (which already means this device's own `run_ticket` concurrency, unrelated to box VM builds).

**Resource cost:** near zero — a few lines in a function that already runs on every device-status poll; the evidence script is dev tooling, not shipped code.

**User capability:** directly serves "status the owner can trust" — CONTEXT.md:1510 already requires a failed SSH read to show `unreachable`, never `idle`; this extends the same discipline to box records, so Gil stops being asked "should I give the box work?" when it's already full.

**Note on prior attempts:** two automated attempts at this ticket already ran in this exact worktree and left WIP backup commits (`ff8b89f6`, `7ff4d60d`, swept by cleanup sweep #629). Their design is sound and I'm reusing it, but I found two concrete defects in their implementation that explain the "mixed" verdict, and I will not repeat them:
1. The evidence script waited on `[data-testid=device-columns]` right after launch, but `DeviceColumns` only renders when `activeTab === 'activity'` (`App.jsx:176-191`, `lib/tabs.js:8`) — the app boots on `'metrics'` (`App.jsx:48`). The wait would stall until its 20s timeout every time. The fix must click the "Activity" tab button first, matching `gate_low_disk_evidence.mjs`'s click-then-wait pattern (line 86-88).
2. Their new dashboard test for the fixture path didn't actually exercise `readFileSync`/`MARVIN_DEVICE_FIXTURE` in `devices.js` — it injected a fake `run` function and called that "testing the contract," which proves nothing about the real code path. It also lived in `devices.test.jsx` (a component-rendering test file) instead of `devices.test.js` (the tracked unit-test file for `getDeviceStatuses`/`defaultRun`). I'll write a real test using `mkdtempSync`/`writeFileSync` against the actual `defaultRun()`.
3. Their code comments cite "(ADR 0074)" for this decision — ADR 0074 already exists and is about pipeline-stage-strip visibility, unrelated. I will not invent or misattribute an ADR; this is a direct extension of the already-recorded CONTEXT.md:1510 decision and needs no new ADR.

## Design decisions resolved myself (not escalating to the owner)

1. **Unreachable always wins over "busy."** CONTEXT.md:1510 already requires a failed SSH read to read `unreachable`, never `idle`. The override only fires when the row's *current* state is `"idle"` — never `"unreachable"` or an already-`"busy"` row from the device's own host job. This is pinned down by existing code/tests, not an open choice.
2. **No new numeric "box slots" field for "Two records for one slot: still 1/1, not 2/1."** `box_build.active_tickets()` already dedupes by `(repo, ticket)`, so true duplicates can't occur at that layer. If more than one distinct non-pending box record exists anyway, the override picks exactly one task (the oldest) for the row's top-level `state`/`task`/`startedAt`, so the box always reports one coherent busy story — never a conflated or doubled one. All records still show individually in `tickets`.

No Decisions section is needed in the PR — both choices are fully determined by existing, already-green code and documented behavior, not open design questions.

## Tests first

`lib/tests/test_device_status.py`:
1. **Core AC** — a single non-pending box ticket on an idle box flips the row to `state:"busy"`, `task`=label, `startedAt`=`started_at`.
2. **Pid died → idle, not busy forever** — regression on top of `test_running_reaps_records_of_dead_runners`: once `box_build.running()` reaps a dead-pid record, `_default_box_tickets()` returns `[]` for it, and `device_statuses()` stays `idle`.
3. **Unreachable over SSH never reads idle; already-busy-by-host-job stays on its own task** — strengthen `test_a_building_box_shows_its_vm_build_whether_busy_or_unreachable`'s two parametrize cases to assert `state` explicitly: host-job-busy case keeps its own `task` (not overridden by the box ticket); off-Tailscale case stays `"unreachable"` (never promoted to busy, never demoted to idle).
4. **Two non-pending records for one physical slot still read as one task** — two live box tickets for different ticket numbers + a pending-settle one → `state:"busy"`, exactly one `task`/`startedAt` (the oldest non-pending), not two conflated entries.
5. **Pending-settle-only tickets never override idle** — a box ticket list of only `pending_settle: true` entries leaves the row `idle`.
6. **Already-busy device unaffected** — a device already `busy` from its own probe/host job keeps that `task`/`startedAt` even with a box ticket present (state isn't `idle`, so the branch never fires).
7. **Dependency failure** — extend the existing `boom()`/`SettleQueueUnreadable` case to also cover `PermissionError`/`OSError` from `box_build.active_tickets()`: `_default_box_tickets()` returns `[]`, never crashes, never silently promotes or demotes state.
8. **Malformed/misuse input** — box ticket entries that are `None`, a bare string, or dicts missing `started_at`/`pending_settle` don't crash `device_statuses()`; a missing `pending_settle` key defaults to "live" (counts as building) — biasing toward a false "busy" over a confirmed false "idle," matching the ticket's own framing.
9. **`_default_box_tickets()`'s shape change** — update `test_box_rows_label_vm_builds_and_pending_settles_from_the_real_reader`'s exact-equality assertion to include the new `pending_settle` field on both the VM-build and settle-pending rows.

`dashboard/test/devices.test.js`:
10. **Fixture env var, exercised for real** — `mkdtempSync`+`writeFileSync` a real devices JSON file, set `MARVIN_DEVICE_FIXTURE` to its path, call `getDeviceStatuses({ now })` with **no** injected `run` (so it goes through the real `defaultRun()`), assert it returns that file's devices and never invokes the Python binary.
11. **Malformed fixture file** — same setup with invalid JSON in the file → surfaces as `error`, never a crash (reusing the existing `bad.error` pattern at line 15-17).

## Task List

1. `lib/device_status.py`: add `"pending_settle": pending` to each row built by `_default_box_tickets()` (line ~67).
2. `lib/device_status.py`: in `device_statuses()`, after merging `box_tickets` into the `BOX_ID` row's `tickets` (line ~135), if `row["state"] == "idle"` and at least one merged ticket has `pending_settle` falsy (guarding non-dict entries with `isinstance(t, dict)`), set `state="busy"`, `task`/`startedAt` from the oldest such ticket.
3. `lib/tests/test_device_status.py`: write tests 1–9 above; run and confirm green, including the existing full file.
4. `dashboard/electron/main/devices.js`: read `MARVIN_DEVICE_FIXTURE` in `defaultRun()`, returning the file's contents directly via `readFileSync`, bypassing `execFile` — mirroring `dashboard/electron/main/index.js:106`'s `MARVIN_MR_FIXTURE` handling.
5. `dashboard/test/devices.test.js`: write tests 10–11 above; run and confirm green.
6. `dashboard/scripts/device_box_busy_evidence.mjs`: new evidence-capture script following `gate_low_disk_evidence.mjs`'s pattern — write a fixture devices array (box row busy, ~48 min elapsed, matching the 2026-12-02 incident), launch the built Electron app with `MARVIN_DEVICE_FIXTURE` set, **click the "Activity" tab button first** (it is not the default tab), then wait for and screenshot the `mac-mini-2012` card in `[data-testid=device-columns]`.
7. Run it (`npm run build` then the script) and `marvin-show` the resulting PNG as the AC's fixture-only screenshot evidence.
8. `CONTEXT.md`: extend the line-1510 note on `device_status.py` to record that a live box record now also overrides a device's own idle reading.
9. Run the full Python and dashboard suites (per the repo's hand-merge rule) before marking ready.