None exists yet — confirming this is new work, not a duplicate. I now have everything needed to write the plan.

## North-star fit

**Reuses before adding anything new:**
- `lib/device_status.py:_row()` / `device_statuses()` — the existing busy/task/startedAt contract (north star 1: minimise). No new row shape, no frontend change at all: `DeviceColumns.jsx:describeDevice()` and `formatElapsed()` already render "busy + elapsed" for any row with `state:"busy"`; the fix only has to make the box row *earn* that state when it's really building.
- `lib/box_build.py:active_tickets()` / `running()` — already dedupes by `(repo, ticket)` and already reaps dead-pid records (`test_running_reaps_records_of_dead_runners`), so the "pid died" break-case is already solved one layer down; this ticket doesn't re-solve it, just doesn't undo it.
- `lib/device_status.py:_default_box_tickets()` (added by #1486) — already builds the ticket rows; I'm adding one field to it, not replacing it.
- `dashboard/scripts/gate_low_disk_evidence.mjs` + `dashboard/src/lib/cdp_capture.js:freePort` + `dashboard/src/lib/screenshot_capture.js:captureLaunchEnv` — the established "env-var-selected fixture, real Electron, CDP screenshot" pattern (same shape as `MARVIN_MR_FIXTURE` in `dashboard/electron/main/index.js`). I'm applying that same pattern to `devices.js`'s already-injectable `run` parameter — no new screenshot machinery.

**Why this is the simplest sufficient approach:** the whole bug is that a box build is real, locally-provable (a live PID on the dispatching Mac) activity that the row's `state` field never saw, because `_default_box_tickets()` only ever *appended* to `tickets` and never touched `state`. The fix is one `if row.get("state") == "idle"` branch — no new state enum, no new UI field, no second "box slots" concept layered next to the existing slots field (which I decided to leave alone — see below).

**Resource cost:** near zero — a few lines in a function that already runs on every device-status poll; the screenshot script is dev-evidence tooling, not shipped code.

**User capability:** directly serves "status the owner can trust" (CONTEXT.md:1510's existing rule — "a failed SSH read is unreachable, not idle" — I'm extending the same discipline to box records) so Gil stops being asked "should I give the box work?" when it's already full.

## Design decisions I resolved myself (not escalating — both are pinned down by existing green tests/docs, not open choices)

1. **Unreachable always wins over "busy."** CONTEXT.md:1510 already says a failed SSH read must read unreachable, never idle. The override I'm adding only fires when the row's current state is `"idle"` — never `"unreachable"` or an already-`"busy"` row from the device's own host job. `test_a_building_box_shows_its_vm_build_whether_busy_or_unreachable`'s second parametrize case (box offline in Tailscale) is already green under this rule and stays green; I'll strengthen its assertion to check `state == "unreachable"` explicitly instead of only `tickets`.
2. **No new numeric "box slots" field.** The "Two records for one slot: still 1/1, not 2/1" break-case doesn't need a new `slotsUsed`/`slotsTotal` pair for box occupancy (that field already means something unrelated — this device's own `run_ticket` concurrency, which `test_box_tickets_appended_to_existing_slot_tickets` already populates independently). Instead, when more than one "running" (non-settle) box record exists — a real possibility if `_pid_alive`'s PID gets reused by an unrelated process after a crash — the override picks exactly one task (the oldest), so the row always reports one coherent "busy" story, never a conflated or doubled one.

## Tests first (`lib/tests/test_device_status.py`, `dashboard/test/devices.test.jsx`)

1. **Core AC** — a running (non-settle) box ticket + an otherwise-idle probe flips the row to `state:"busy"`, `task` = the ticket's label, `startedAt` = its `started_at` (so the frontend's existing `formatElapsed` shows "how long it has run").
2. **Pid died → idle, not busy forever** — `_default_box_tickets()` sees no entry once `box_build.running()` has reaped the dead-pid record (integration-level regression test on top of `test_running_reaps_records_of_dead_runners`, which already covers it one layer down); confirm `device_statuses()` stays `idle`.
3. **Unreachable over SSH never reads idle** — strengthen `test_a_building_box_shows_its_vm_build_whether_busy_or_unreachable`'s offline-Tailscale case to assert `state == "unreachable"` (not promoted to busy, not demoted to idle).
4. **Two running records for one physical slot still read as one task** — two live (non-settle) box tickets for different ticket numbers → row shows exactly one `task`/`startedAt` (the oldest), `state:"busy"`, not two conflated/duplicated entries.
5. **Already-busy or genuinely idle devices unaffected** — a box ticket list of `[]` leaves state untouched (already covered by `test_no_box_work_adds_no_tickets_key`, extend to assert `state` too); a device already `busy` from its own host job keeps that `task` (already covered by the first parametrize case in test 3's twin).
6. **Dependency failures** — extend the existing `boom()` test (`SettleQueueUnreadable`) to also cover `PermissionError`/`OSError` from `box_build.active_tickets()` — still `[]`, never a crash, never idle silently promoted or demoted.
7. **Malformed/misuse input** — box ticket entries that are `None`, a bare string, or dicts missing `started_at`/`pending_settle` don't crash `device_statuses()`; a missing `pending_settle` key defaults to "live" (matches the ticket's own bias: better a possible false "busy" than a confirmed false "idle").
8. **`_default_box_tickets()`'s shape change** — update `test_box_rows_label_vm_builds_and_pending_settles_from_the_real_reader`'s exact-equality assertion to include the new `pending_settle` field on both the VM-build and settle-pending rows.
9. **Fixture env var (dashboard)** — new test in `devices.test.jsx`: `MARVIN_DEVICE_FIXTURE` set to a temp JSON file makes `getDeviceStatuses()` (no `run` override) return that file's content; a malformed fixture file surfaces as `error`, never a crash (reusing the existing `bad.error` pattern).

## Task List

1. `lib/device_status.py`: add `"pending_settle": pending` to each row built by `_default_box_tickets()`.
2. `lib/device_status.py`: in `device_statuses()`, after merging `box_tickets` into the `BOX_ID` row's `tickets`, if `row["state"] == "idle"` and at least one merged ticket has `pending_settle` falsy, set `state="busy"`, `task`/`startedAt` from the oldest such ticket (guard non-dict entries with `isinstance(t, dict)`).
3. `lib/tests/test_device_status.py`: write tests 1, 3, 4, 5, 6, 7, 8 above; run and confirm green.
4. `dashboard/electron/main/devices.js`: read `MARVIN_DEVICE_FIXTURE` in `defaultRun()` (reusing the `MARVIN_MR_FIXTURE` convention) — return the file's contents directly, bypassing `execFile`.
5. `dashboard/test/devices.test.jsx`: write test 9 above; run and confirm green.
6. `dashboard/scripts/device_box_busy_evidence.mjs`: new evidence-capture script following `gate_low_disk_evidence.mjs`'s pattern — write a fixture devices array (box row busy, ~48 min elapsed, matching the 2026-12-02 incident), launch the built Electron app with `MARVIN_DEVICE_FIXTURE` set, screenshot the `mac-mini-2012` card in `[data-testid=device-columns]`.
7. Run it (`npm run build` then the script) and `marvin-show` the resulting PNG to Gil as the AC's evidence.
8. `CONTEXT.md`: extend the line-1510 note on `device_status.py` to record that a live box record now also overrides a device's own idle reading.
9. Full suite (Python + dashboard) before marking ready, per the repo's hand-merge rule — the prior attempt's only recorded failure was a `git commit` crash during automated verification, not a design problem, so double-check lint/tests are clean before the commit step this time.