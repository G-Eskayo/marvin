## North-star fit

- **Reuses before adding anything:** `lib/device_status.py`'s box-ticket merge added for #1486 (`_default_box_tickets()` at `lib/device_status.py:52-68`, merged into the `mac-mini-2012` row at `device_statuses():130-136`) already reads `box_build.active_tickets()` and lists VM builds/pending settles — it just never updates the row's `state`/`task`/`startedAt`, which is exactly the gap #1523 reports. The #1486 design doc (`docs/design/pipeline-g-eskayo-marvin-1486.md:8`) explicitly recorded "no frontend change is needed" because `DeviceColumns.jsx` already renders `state`/`task`/`startedAt`/`tickets` generically (`DeviceColumns.jsx:8,65-76`) — that contract still holds, so the fix stays backend-only. For the screenshot AC, `dashboard/electron/main/index.js:101-109`'s `MARVIN_MR_FIXTURE` pattern (env var swaps a live GitHub read for a JSON fixture file) is the existing precedent to copy into `devices.js`, and `dashboard/scripts/gate_low_disk_evidence.mjs` / `merge_motion_evidence.mjs` are the existing "launch built app, screenshot a locator, never touch the real store" evidence-script pattern.
- **Simplest sufficient approach:** no new status enum, no new slot-count field, no frontend change. Just: when the box's row is otherwise `idle`, let a live (non-settle-pending) box-ticket record flip `state`/`task`/`startedAt`, same shape `DeviceColumns.jsx` already draws for run_ticket slots.
- **Resource cost:** negligible — one extra filter over an already-computed small list per `device_status.py` run (which itself runs on an 8s dashboard cache, `devices.js:7`). No new polling, no new files, no new SSH calls.
- **User capability:** this directly fixes the north-star-3 test case from the ticket itself — Gil asked "should I give it work?" while trusting a wrong "idle" reading. Fixing the signal keeps his judgement calls informed rather than misled; it doesn't automate anything away from him.

## Tests to write first

In `lib/tests/test_device_status.py` (extending the existing `rows()`/`DEVICES` fixtures and `isolate_box_tickets` pattern already there):

1. **Core bug (AC1):** a live, non-pending box ticket (`box_tickets=[{..., "started_at": ..., "pending_settle": False}]`) with the box's own probe/local state saying `{"busy": False}` → row `state == "busy"`, `task` names the ticket, `startedAt` matches. (Today this stays `"idle"` — this test fails on current code, confirming the bug.)
2. **Dead pid, not busy forever** (ticket's attack #1): simulate via `box_tickets=[]` (standing in for `box_build.running()` having already dropped the dead-pid record, which it already does) on a row that was previously busy from a live record → `state == "idle"` again, not stuck busy.
3. **Box unreachable over SSH never idle** (ticket's attack #2): `online=()` or `probe` returning `None` for the box's host, with a live box ticket present → row `state == "unreachable"` (never `"idle"`, and not silently forced to `"busy"` either — unreachable wins).
4. **Two records, still one task, not two** (ticket's attack #3): two active (non-pending) box tickets for different ticket numbers (the Mac-side race where a second `run()` starts before the first gets refused on the box's flock) → `state == "busy"` with exactly one `task`/`startedAt` (the earliest), never a doubled/summed indicator.
5. **Pending settle alone is not "busy"** (misuse the ticket's list didn't name — the box's own correctness contract): `box_tickets=[{"pending_settle": True, ...}]` only, no genuinely running build → row stays `"idle"` (the box's one VM slot is actually free; a queued settle must not make Gil think it's full).
6. **Dependency failure:** `_default_box_tickets()`'s underlying `box_build.active_tickets()` raising (settle queue unreadable / permission denied) → already caught by the existing `except Exception: return []` in `_default_box_tickets`; add a test proving the row stays `"idle"`/unaffected rather than erroring.
7. **Malformed/missing data:** an active ticket with `started_at: None` or `""` → `state` still flips to `"busy"`, no crash (frontend already tolerates a missing `startedAt`, `DeviceColumns.jsx:8`).
8. **Stale orphan record:** box ticket data present but `"mac-mini-2012"` isn't in the `devices` registry at all → no crash, no stray row created.
9. **Repeats/idempotency:** call `device_statuses()` twice with the same inputs → identical results both times (no shared-list mutation leaking state between calls, no ticket-list growth).
10. Update the one existing test whose exact-equality assertion will need the new field: `test_box_rows_label_vm_builds_and_pending_settles_from_the_real_reader` (`lib/tests/test_device_status.py:290-304`) — add `"pending_settle": False` / `True` to its expected dicts, since `_default_box_tickets()` must now expose that flag for #4/#5 above to work.

In `dashboard/test/devices.test.js` (extending the existing `getDeviceStatuses` describe block):

11. `MARVIN_DEVICE_FIXTURE=<path>` makes `getDeviceStatuses` read that JSON file verbatim and never call `run` (mirrors the existing "caches briefly / never idle on failure" test right above it) — this is what lets the screenshot evidence script run without a real box or Python.

## Decisions

None — the ticket is concrete and every open question (whether a pending-settle-only record should count as "busy", which duplicate record wins) has a defensible technical answer justified above, not a product choice for the owner.

## Task List

1. `lib/device_status.py`: in `_default_box_tickets()`, add `"pending_settle": pending` to each returned ticket dict (the value already exists locally as `pending`, just wasn't kept).
2. `lib/device_status.py`: in `device_statuses()`, after the existing box-ticket merge loop (`:130-136`), when the row's `id == BOX_ID` and its current `state == "idle"`, pick the first entry in that call's `box_tickets` list with a falsy `pending_settle`; if one exists, set `row["state"] = "busy"`, `row["task"] = <its label>`, `row["startedAt"] = <its started_at>`.
3. `lib/tests/test_device_status.py`: add tests 1–9 above and update test 10's expectations.
4. `dashboard/electron/main/devices.js`: add `MARVIN_DEVICE_FIXTURE` support in `getDeviceStatuses` (read the file instead of calling `run`), following `dashboard/electron/main/index.js:101-109`'s existing fixture pattern.
5. `dashboard/test/devices.test.js`: add test 11.
6. Add `dashboard/scripts/device_box_busy_evidence.mjs`: launch the built app with `MARVIN_DEVICE_FIXTURE` pointing at a small fixture JSON (box row `state: "busy"`, a VM-build task, a realistic ~48 min `startedAt`), open the tab that renders `DeviceColumns` (confirm the exact nav button text by reading the sidebar/nav component in `dashboard/src/App.jsx` at implementation time), and screenshot just that device card — following `dashboard/scripts/gate_low_disk_evidence.mjs`'s launch/CDP/screenshot shape.
7. Run the new evidence script once, `marvin-show` the resulting PNG to Gil as the AC2 artifact, and confirm `node_modules`/vitest suites (`lib/tests`, `dashboard/test`) still pass in full before opening the PR.