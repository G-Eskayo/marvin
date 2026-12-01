## North-star fit

**Reuses before adding anything new:**
- `dashboard/webhook-server/merge_stage_relay.js`'s `createStageRelay`/`createLiveMerges` — the exact "push to every peer, one ordered line per host, quiet-skip-and-retry on failure, never relayed onward" mechanism already built for merge stages (marvin#231 follow-up). This ticket generalizes it from a merge-specific message to a generic `{kind, machine, seq, at, payload}` envelope instead of inventing a second relay.
- `dashboard/webhook-server/ticket_stages.js`'s `recordStage` — the Node-side mirror of `lib/ticket_stages.py` that already writes the identical on-disk format; extended (not replaced) with a raw-event writer so a replicated remote event keeps its true origin timestamp/machine instead of getting a fresh Node-side timestamp.
- `dashboard/electron/main/device_identity.js`'s `peerHosts()` (peer discovery over Tailscale, port 7878) and `allowedPeerAddress` (Tailscale/loopback-only guard) — reused for the new peer calls, with one addition: an OS filter matching `lib/machine_profile.py`'s already-existing `remote_macs()` semantic (missing `os` = macOS, anything else excluded), since `peerHosts()` today has no such filter despite its own comment ("every other registered **Mac**") implying one was intended. I'm not touching the existing merge-stage call sites — just not repeating their gap in new code.
- `lib/work_nudge.py`'s exact "fire a detached, non-blocking subprocess; a failure only means the thing watching is a little behind" pattern — reused for the one new hot-path call site that matters (`skill_activity.py`'s PostToolUse hook, which fires on *every* tool call and today spawns nothing at all).
- `lib/peer_care.py`'s existing liveness triggers (IPN-bus peer-online edge, code-sync-end probe, "I'm back" boot announce, manual check) — reused as the catch-up trigger from the side that stayed up, instead of building a second liveness watcher.
- `brain-map/DesktopLive/main.swift`'s existing `NSWorkspace.didWakeNotification` observer (already wired for window reconciliation) — reused as the catch-up trigger from the side that was asleep, instead of building a new wake-watcher daemon.
- `lib/mr_notification.py`'s existing `http://localhost:7878/...` POST pattern — validates that a Python caller hopping to its own machine's already-running webhook server, rather than reaching peers directly, is the established norm.
- `lib/session_work.py`'s `remote_peers()`/short-timeout-GET pattern and `lib/machine_profile.py`'s `registry_id()`/`remote_macs()` — reused on the Python side for machine identity and (where Python needs a peer list at all) the Mac-only filter.

**Why this is the simplest sufficient shape:** every actual cross-Tailscale call stays inside the one process that's already always running and already Tailscale-guarded (the Node webhook-server) — exactly where merge-stage relay already lives. Python writers never talk to a peer directly; they do one cheap local write (append to a small per-machine outbox, capped at 500 like `activity.jsonl` already is) and one local hop. No new always-on daemon, no new port, no new peer-discovery mechanism, no polling loop anywhere — every push and every catch-up is trigger-fired (a write happened; a peer came back; this Mac woke up).

**Where it spends vs. saves:** it adds one detached-subprocess spawn to `skill_activity.py`'s hook (today zero), which is a real, measurable cost multiplier on the single hottest path in the system — called out explicitly below as a Decision rather than a unilateral call, since it trades directly against north star 1. Everywhere else it adds negligible cost (one more field on records that already exist, one more line in files that are already bounded).

**Phone-OS direction:** cross-machine shared truth with no central hub is a precondition for "MARVIN is one system across machines" (north star 5) and for a mobile dashboard later showing the same state regardless of which Mac is reachable — this is infrastructure the phone surface will eventually read from too.

**More capable or more passive:** purely operational/observability plumbing — Gil sees one consistent picture instead of two partial ones. Doesn't change what Gil does himself.

## Design summary

Three local sources get a `machine` + `seq` tag and a push:
- `lib/ticket_stages.py` (`machine` already present; add `seq`)
- `lib/job_events.py` (has neither today; add both)
- `brain-map/scripts/skill_activity.py` (has neither today; add both)

Each, right after its own local write, calls a new `lib/activity_relay.py`:
- `next_seq()` — a small fcntl-locked counter file (mirrors `job_events._Run._mutate`'s lock pattern), assigned **synchronously** in the caller (so causal order within one process is preserved even though delivery is async).
- `push(kind, payload)` — appends `{seq, kind, machine, at, payload}` to a new bounded per-machine outbox (`~/.claude/logs/activity-outbox.jsonl`, trimmed to 500 lines, same cap convention as `activity.jsonl`), then spawns a detached subprocess (identical mechanics to `work_nudge.nudge()`) that POSTs the envelope to this machine's own webhook server at `POST /activity-event` (localhost, short timeout, swallow all errors — never raises, matching every existing "recording must never break the thing it observes" docstring in this codebase).

The webhook server (`dashboard/webhook-server`) gains:
- `activity_relay.js` — `createActivityRelay`, generalizing `createStageRelay`'s per-peer ordered queue + quiet-skip-retry to the generic envelope; filters peers to macOS devices only (new `macPeerHosts()` in `device_identity.js`, mirroring `machine_profile.remote_macs()`'s semantic — excludes mac-mini-2012 per ADR 0069); exposes `relay(envelope)` (outbound fan-out) and `receive(envelope)` (inbound dedupe-by-`(machine,kind)`-max-seq, dispatch by `kind`, **never relayed onward**, exactly matching `/merge-stage`'s existing rule).
- `POST /activity-event` — Tailscale/loopback-guarded (`allowedPeerAddress`), validates with a new `cleanActivityMessage` (mirrors `cleanStageMessage`), calls `receive()`.
- `GET /activity-events?since=<seq>` — Tailscale/loopback-guarded, serves this machine's own outbox entries with `seq > since`, plus the lowest seq still retained (so a requester whose gap exceeds what's retained can detect it and jump forward instead of retrying forever).
- `POST /activity-catch-up {peer}` — local-only trigger: for a given peer (or all), reads this machine's persisted `lastSeenSeq[peer]` (`~/.claude/logs/activity-relay-state.json`), GETs that peer's `/activity-events?since=...`, and feeds each result through the same `receive()` used for live pushes (so dedupe/dispatch logic isn't duplicated).
- Dispatch targets, by `kind`:
  - `ticket_stage` → extend `ticket_stages.js` with a raw-event append (keeps the original `timestamp`/`run_id`/`machine` instead of `recordStage`'s "build a fresh event" shape).
  - `job_event` → new small `job_runs.js` mirroring `job_events.py`'s `{job, label, runs:[...]}` shape (replace-by-run-id, keep last 20) — the one genuinely new Node file, since no mirror exists yet (unlike ticket_stages).
  - `activity` (pulses) → append the line to local `activity.jsonl`, trimmed to 500 — **push-only, no backfill**: pulses are already documented (`brain-map/CONTEXT.md`, "Live event... a pulse, brief then gone") as inherently ephemeral, so a pulse missed during an outage is dropped by design, not a bug. `/activity-catch-up` only ever backfills `ticket_stage`/`job_event`.

Catch-up triggers (both converge on `POST /activity-catch-up`, belt-and-suspenders for the two different root causes in the ticket's attack list):
- **Network partition** (both Macs unreachable to each other, no sleep involved): `lib/peer_care.py`'s `handle()` already classifies a peer `healthy` again after an incident (`"recovered"` action) — add one call there to trigger local catch-up for that peer.
- **This machine slept** (the MacBook): `brain-map/DesktopLive/main.swift`'s existing `didWakeNotification` case (already calling `scheduleReconcile`) gets one more detached call, driven by a new small pure function in `Activity.swift` (next to the existing `activityCall`/`newActivityLines`) so it stays unit-testable without AppKit.

`machine_profile.remote_macs()`-equivalent filtering keeps mac-mini-2012 out of both the push fan-out and the catch-up peer list; it's never asked to relay (it holds no secrets, is pull-only, ADR 0069) and never contacted as a target.

## Decisions

## Decisions
<!-- marvin:decisions -->
### pulse-volume: How should activity.jsonl pulses relay cross-machine, given the hook fires on *every* tool call and today spawns nothing at all?
- [ ] A: Relay every pulse (max fidelity — a Mini click lights the laptop's map for every tool call, matching local behavior exactly) — doubles the per-tool-call process-spawn cost on both Macs, every session, forever
- [ ] B: Relay only named-Skill pulses (skip the generic "MARVIN" catch-all for raw Bash/Read/Edit/etc. outside a named skill) — cuts relay volume to roughly the Skill-invocation rate; plain tool calls still show locally but don't cross machines live
- [ ] C: Coalesce rapid repeats before relaying (skip relaying a pulse for the same skill/tool if one already went out in the last 1-2s) — keeps visual fidelity (pulses are already brief) while capping worst-case burst volume

## Tests to write first

Mirrors the ticket's "How we'll try to break it" and Attacks list, plus the misuse categories the north stars require (bad/empty/huge/malformed input, each dependency failing, repeats/concurrency/wrong order, wrong permissions, stale state, a person's mistakes). Tested against the real file formats/locks these modules already use, not mocks, wherever a mock could hide a real bug (lock contention, JSON shape, cap trimming).

1. **A push lost mid-flight** (`activity_relay.test.js`): one peer POST fails → `relay()` marks that host quiet for `quietMs` (reusing `createStageRelay`'s existing quiet-window test shape) and the *next* event still gets queued correctly; the caller (`push()` in Python) never sees the failure.
2. **Both Macs offline an hour, then reconnected** (`test_peer_care.py` + `activity_relay.test.js`): simulate `peer_care.handle()` transitioning `unhealthy → healthy` with an open incident → asserts `/activity-catch-up` is called for that peer; a fake peer `/activity-events` response is applied via `receive()` and `lastSeenSeq` advances.
3. **A burst of 500+ events while offline** (`test_activity_relay.py` + `activity_relay.test.js`): outbox exceeds cap during the outage → `/activity-events` response reports its lowest retained seq; a requester whose `since` is older than that advances its cursor to the reported floor instead of retrying the unreachable range forever.
4. **Three machines — the Linux box** (`device_identity.test.js` or new `mac_peers.test.js`): a registry entry with `os: "linux"` (or none, matching `mac-mini-2012`'s shape) and a `tailscale_hostname` is excluded from `macPeerHosts()`'s result, and `/activity-event`/`/activity-catch-up` never target it.
5. **No polling loop** (`activity_relay.test.js`, behavioral not grep-based): with a fake peer list and a fake clock advanced repeatedly and zero triggers fired, assert zero `post`/`get` calls were made — proves the mechanism is purely reactive.
6. **Drop duplicates**: the same `(machine, kind, seq)` envelope delivered twice — once live via `/activity-event`, once again via backfill replay — is applied exactly once to the local store (`receive()` idempotency test); and a live push racing ahead of an in-flight backfill reconciliation never regresses `lastSeenSeq` (max(), never overwrite-down).
7. **Bad/empty/huge/malformed input** (`activity_relay.test.js`): `/activity-event` with a missing `machine`/`seq`/`kind`, wrong types, an oversized `payload`, or non-JSON body is rejected by `cleanActivityMessage` without writing anything or crashing the server (mirrors `cleanStageMessage`'s existing test coverage).
8. **Each dependency failing**:
   - Local webhook server not running/unreachable when `push()` fires → the originating hook/`record_stage()`/job-run call still succeeds and returns normally (`test_activity_relay.py`, `test_ticket_stages.py`, `test_job_events.py`).
   - Disk/lock failure writing the local outbox → `push()` swallows it (same "`_mutate`'s own failure disables recording for this run" guarantee job_events already has).
9. **Repeats, concurrency, wrong order**:
   - Two threads calling `next_seq()` concurrently never hand out the same number (lock correctness, `test_activity_relay.py`).
   - Rapid successive `record_stage()` calls for the same ticket arrive at a peer in the order sent (Node's per-host ordered queue), not interleaved with another ticket's events.
10. **Wrong permissions/machine**: `/activity-event` and `/activity-events` reject a non-Tailscale, non-loopback remote address (`allowedPeerAddress` reuse) — same test shape as `merge_stage_relay.test.js`'s existing coverage.
11. **Stale state**: `lastSeenSeq` and the outbox survive a webhook-server restart (round-trip through their JSON state files) — a relaunch doesn't re-request everything from scratch or re-accept already-seen events.
12. **A person's mistakes**: a hand-corrupted `activity-outbox.jsonl` or `activity-relay-state.json` (truncated JSON, wrong shape) is treated as empty/unknown rather than crashing the reader (matches `job_events._parse`/`ticket_stages.read_stages`'s existing try/except-and-degrade pattern).
13. **Acceptance: Mini build lights the laptop's map, and the reverse** (end-to-end-ish, `activity_relay.test.js` + `test_activity_relay.py`): a `record_stage()` call on one machine's simulated outbox, pushed and received by the other, appears in the receiving machine's local `ticket-stages/<key>.json` with the *origin* machine tag and *origin* timestamp preserved.
14. **Acceptance: wake catches up, no duplicates** (`ActivityTests.swift`): the new pure wake-catch-up function returns the catch-up command only on the `"wake"` trigger (not `"screens-wake"`/`"session-active"` etc., unless intended), and calling it twice in a row (simulating a flappy wake notification) doesn't double-fire persistent state (idempotent via the same `receive()` dedupe).

## Task List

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