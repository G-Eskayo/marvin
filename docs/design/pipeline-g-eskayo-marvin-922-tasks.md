1. Add `machine` + `seq` tagging to the three local writers:
   1. `lib/ticket_stages.py::record_stage` — add `seq` (already has `machine`).
   2. `lib/job_events.py::_Run.record` — add `machine` (via `machine_profile.registry_id()`) and `seq`.
   3. `brain-map/scripts/skill_activity.py::entry_for` — add `machine` and `seq`.
2. Build `lib/activity_relay.py`: locked `next_seq()` counter file, bounded local outbox append (cap 500), `push(kind, payload)` using the `work_nudge.py`-style detached, non-blocking local POST to `http://localhost:7878/activity-event`.
3. Wire `push()` into the three writers from step 1, right after their own local write (never before — so a relay failure can't suppress the local record).
4. Add `macPeerHosts()` to `dashboard/electron/main/device_identity.js` (OS-filtered, mirroring `machine_profile.remote_macs()`'s semantic).
5. Build `dashboard/webhook-server/activity_relay.js`: `createActivityRelay` (generalized `createStageRelay`), `cleanActivityMessage` (generalized `cleanStageMessage`), `receive()` with max-seq dedupe per `(machine, kind)` and dispatch by kind, never relayed onward.
6. Build `dashboard/webhook-server/job_runs.js`: Node mirror of `job_events.py`'s on-disk shape (replace-by-run-id, keep last 20), used only by the relay's `job_event` dispatch.
7. Extend `dashboard/webhook-server/ticket_stages.js` with a raw-event append path that preserves the original `timestamp`/`run_id`/`machine` (refactor `recordStage` to build on it, so there's one writer, not two).
8. Wire into `dashboard/webhook-server/index.js`: `POST /activity-event`, `GET /activity-events?since=`, `POST /activity-catch-up`, all behind `allowedPeerAddress`; persist `lastSeenSeq` and the local outbox's own state to `~/.claude/logs/activity-relay-state.json`.
9. `lib/peer_care.py`: on `handle()`'s `"recovered"` action, fire a local `POST /activity-catch-up {peer}` (fire-and-forget, matching its existing `tell`/`notify_owner` injection style for testability).
10. `brain-map/DesktopLive/Activity.swift`: add a pure function deciding whether a given system-event label should trigger catch-up (and for which peers, from the loaded device registry), tested in `ActivityTests.swift`.
11. `brain-map/DesktopLive/main.swift`: call it from the existing `didWakeNotification` case, shelling out detached (matching the existing `tailscaleBinary` `Process` precedent at line 464) to trigger local catch-up.
12. Resolve the `pulse-volume` Decision and implement the chosen pulse-relay scope in `skill_activity.py`/`entry_for`'s call into `push()`.
13. Update `brain-map/CONTEXT.md`'s "Live event" bullet ("Live events exist only on the local machine") to reflect the new cross-Mac sharing, scoped precisely to what actually crosses (ticket stages/job events always; pulses per the Decision).
14. Write all tests from the Tests section above, in their respective existing suites (`lib/tests/`, `dashboard/test/`, `brain-map/DesktopLive/tests/`).
15. Run the full Python + dashboard test suites (per the "Full suites before a hand-merge" rule) before opening the PR.