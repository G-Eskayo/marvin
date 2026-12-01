# ADR 0083: Cross-machine Activity Sync (Shared Truth for Activity Events)

**Date:** 2026-12-01  
**Status:** Accepted  
**Deciders:** Gil, MARVIN  

## Context

MARVIN runs on two Macs (Mini and MacBook Pro). Each generates activity:
- Ticket stages (planning, executing, verifying, merging, etc.)
- Job runs (pipeline scans, skill work, peer care)
- Skill activity (tool calls, file edits, reads)

Previously, each Mac saw only its own activity in the dashboard/map. The MacBook Pro had no view of what the Mini was building; the Mini had no view of what the MacBook was planning. This meant:
1. **Stale dashboards**: a person switches machines and sees outdated work
2. **Missed work**: the map didn't show cross-machine pipelines (e.g., the Mini ran a ticket, the MacBook continued it)
3. **Hidden failure**: the Mini's failed build was invisible from the MacBook until manually checked

## Decision

**Shared truth for activity**: each Mac pushes its own activity to the other as it happens, so every dashboard shows complete, current work from both machines with no hub.

Mechanism:
- Every event (ticket-stage, job-run, skill-activity) tagged with `{machine, seq}` for ordering
- Sender: push to peers after recording locally (best-effort, never blocks)
- Receiver: `POST /activity-push` applies if `seq > watermark[origin]` (deduplicate), `GET /activity-events?since=N` for catch-up
- Trigger: `peer_care.handle("healthy")` pulls backlog once per reconnect (no polling)

## Rationale

1. **No hub**: both Macs can reach each other (Tailscale), no central server needed; matches phone-OS direction (ADR 0020: every view trustworthy without pointing to one machine)
2. **Reuses existing**: push pattern mirrors merge_stage_relay (per-peer serialized queue), locking mirrors job_events._mutate, watermark dedup mirrors session activity
3. **Bounded**: catch-up pulls one bounded GET per peer per reconnect (no clock, no polling), not a persistent queue or archive
4. **Tolerant**: out-of-order arrival (retries), network loss (next reconnect catches up), gaps (bounded by next reconnect), malformed events (validation + 400)
5. **Ordering**: per-machine sequence counter (shared by Python and Node) ensures events within one machine stay ordered; global per-peer queue serialization ensures no interleaving
6. **Failure contained**: push never blocks emitter (async relay thread), push errors don't appear in job logs, receiver errors don't corrupt local stores

## Decisions

### box-trust: Include mac-mini-2012 (untrusted box)?

The 2012 Linux mini runs untrusted code (ADR 0082). Three choices:
- **A**: Full peer (same push/pull as the two Macs). Simplest; already watches Mini (ADR 0081); matches "every Mac pushes."
- **B**: Receives everything, pushes sanitized (size cap, plain-value checks). Display data, not memory; not full quarantine.
- **C**: Excluded for now. Box not in `peerHosts()` target list; revisit if/when it starts running tickets.

**Chosen: C (Excluded for now)**. Reason: ticket-stages and job-runs describe pipeline work that only full Macs run. Activity data from an untrusted machine adds complexity without current benefit (no pipeline work there to sync).

## Implementation

### New modules

- `lib/activity_seq.py` / `dashboard/webhook-server/activity_seq.js`: atomic sequence counter (shared by both languages)
- `lib/activity_watermarks.py` / `dashboard/webhook-server/activity_watermarks.js`: receiver-side watermark map
- `lib/activity_relay.py`: per-peer async relay with quiet backoff (Python)
- `lib/activity_catchup.py`: bounded pull + apply logic (triggered by `peer_care`)
- `dashboard/webhook-server/activity_sync.js`: webhook handlers (`POST /activity-push`, `GET /activity-events`)

### Modified

- `lib/ticket_stages.py`: add locking (`_write_stage_event`), seq tagging, relay push
- `dashboard/webhook-server/ticket_stages.js`: add locking (`writeStageEventLocked`), seq tagging, relay push  
- `lib/job_events.py`: seq tagging, relay push on finish
- `brain-map/scripts/skill_activity.py`: add locking, seq tagging, relay push
- `lib/peer_care.py`: add activity catch-up call when peer becomes "healthy"
- `dashboard/webhook-server/index.js`: wire new routes

### Event schema

Each event includes `{machine, seq}`:
- Ticket-stage: `{stage, status, detail, timestamp, machine, seq, ...}`
- Job-run: `{id, status, started_at, finished_at, steps, machine, seq, ...}`
- Activity line (skill call): `{skill, ts, tool, machine, seq, ...}`

Receiver push endpoint wraps in envelope:
```json
{
  "kind": "ticket-stage|job-event|map-line",
  "machine": "mac-mini-1",
  "seq": 42,
  "ticket_number": 318,
  "repo": "G-Eskayo/marvin",
  "data": { event object }
}
```

### Watermark schema

`~/.claude/logs/activity-watermarks.json`:
```json
{
  "mac-mini-1": 42,
  "macbook-pro-1": 37
}
```

One entry per remote machine (no self entry); value is highest seq applied from that origin.

## Tests

1. Dedup: same `(machine, seq)` delivered twice → applied once
2. Out-of-order: seq N+2 before N+1 → both applied, gap closed on next catchup
3. Concurrent writes: Python + Node writing same ticket file at once → no loss, no corruption
4. Lost event (push failed): recovered by next reconnect's catch-up
5. Malformed push → 400, never applied, never crashes
6. Address check: non-loopback, non-Tailscale → 403
7. Unregistered machine in push → 400
8. Watermark file missing → treated as 0, next catchup recovers
9. Repeating triggers (two catch-ups at once) → per-peer lock prevents both running

## Consequences

- **Pro**: dashboards now show cross-machine work in real time, no gaps, no polling
- **Pro**: catch-up on reconnect recovers lost events, bounded (no infinite resend)
- **Pro**: ordered within one machine, no duplicate events on receiver
- **Con**: adds ~10 new files/modules to maintain
- **Con**: push relay thread means each event has ~100ms async latency to peers
- **Con**: catch-up pulls are bounded to 100 events per peer per reconnect (may need multiple cycles for large backlogs, but rare)

## Related

- ADR 0020: Phone-OS vision (every view trustworthy without a hub)
- ADR 0032: Primary host (the Mini is "home", MacBook is roaming)
- ADR 0081: Peer care (the Mini watches the MacBook, the box watches the Mini)
- ADR 0082: Untrusted box (mac-mini-2012 runs untrusted code; decision above governs sync inclusion)
