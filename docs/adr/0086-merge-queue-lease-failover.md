# 0086 — Merge queue lease failover: laptop takes over when Mini is unreachable

## Status

Accepted (2026-12-06), implementation in progress

## Context

The merge queue runs on the Mac mini by design (ADR 0032: primary automation host). When the Mini is unreachable (network down, power off, sleeping) or unhealthy (disk full, out of memory), the queue stalls — no PRs merge, and the owner must manually intervene by switching to the laptop's `/approve` endpoint. This violates north star 2 (reliability) and north star 5 (every machine works, none overloaded).

Both machines already run `dashboard-webhook` from the same synced code (ADR 0032: asymmetric treatment post-#112). The merge gate (`merge.js`) is identical on both. The merging infrastructure exists on both Macs; what's missing is *permission* (authority) to decide who actually merges.

The ticket pipeline's own failover uses a git-coordinated "claimed" label; the merge queue's decision must be faster — a human waiting for approval doesn't have time for label-write round-trips. The decision must also survive a brief network blip without flapping.

## Decision

**One lease file, two trigger-based renewals:**

- **Lease shape** (`~/.claude/logs/merge-lease.json`): `{ holder, since, reason }` — single authority, atomic write via temp file + rename (same idiom already in `merge_queue.js` and `merge_progress.js`).
- **Holder** (`mac-mini-1` or `macbook-pro-1`): only these two can claim; pull-only box (`mac-mini-2012`) explicitly forbidden (ADR 0069).
- **TTL** (time-to-live / lease term): how long without renewal before another machine can claim. Decision in ticket #1275: pick one of 60s / 180s / 300s.
- **Renewal triggers** (no new timer): on existing triggers that already prompt the merge queue — Approve clicks, GitHub change pings, startup. Mini renews as long as `isHealthyToHoldLease()` returns true (disk OK, memory not under pressure). If it fails, renewal stops; the lease lapses; laptop claims on its next trigger.
- **Approval forwarding**: when `/approve` arrives on a non-holder (laptop receiving while Mini holds), if the holder is reachable, forward the POST; if holder is unreachable or lease lapsed, claim locally and proceed.
- **Queue mirroring**: a non-holder mirrors the queue via `GET /merge-queue` on the same trigger-based rhythm (not polling), so when it claims, `drain()` runs against an already-current queue.
- **In-flight continuity**: on claim, re-queue (don't re-run) any PR shown running on the previous holder (via existing `merge_stage_relay.js` state), relying on GitHub-state-authoritative idempotency (#1106).

## Consequences

**Reliability:**
- When the Mini goes unreachable, the laptop automatically takes over within one lease-TTL (the ticket decision picks the tradeoff: 60s = fast, 300s = tolerates blips).
- Split-brain avoided: the queue itself (GitHub-state-authoritative) prevents double-merge; the lease prevents even attempting a race.
- Brief network blips don't cause flapping: the holder must actually be unreachable or unhealthy to lose authority, not just briefly unreachable.

**Operational:**
- No new daemon or timer; uses existing trigger infrastructure.
- No new transport; uses existing `/approve` and `/merge-queue` endpoints plus one lightweight unreachable probe (extracted from `approve_stream.js`'s existing implementation).
- Box (`mac-mini-2012`) gets a "Mini down, laptop silent — neither can merge" report after a grace period with no laptop claim, using existing `peer_care.py` incident budget (not spam).

**Integration points:**
- `merge_lease.js`: new lease store (atomic writes, TTL check, health gate).
- `probe_unreachable.js`: extracted connection-timeout detection (reusable by webhook server and Electron GUI).
- `merge_queue.js`: `replace()` method for queue mirroring.
- `merge.js`: `isHealthyToHoldLease()` check wired to existing `runDiskFirstAid` and `memoryGuardCheck`.
- `index.js` (`/approve` handler): lease check + forwarding before calling `mergeQueue.approve()`.
- `merge_progress.js` (`GET /merge-queue` response): enriched with current holder, since, reason.
- `peer_care.py`: mini-down relay to laptop (or add laptop to watch map, per ticket Decision).
- `mr_notification.py`: one takeover notice per incident (via `rebuild_check.js`'s detached-spawn pattern).

**Decisions delegated to ticket #1275:**
- `lease_ttl`: 60s (fast) vs 180s (margin) vs 300s (blip-tolerant)?
- `peer_down_wiring`: add laptop to `peer_care.json`'s watch, or lightweight relay POST?
- `box_report_grace`: one lease-TTL or 2x lease-TTL before "neither can merge" notice?

## Implementation checklist

- [x] Lease store (atomic writes, TTL, health gate, box-exclusion guard)
- [x] Probe helper (connection-timeout unreachable detection)
- [x] Queue store mirror extension (`replace()`)
- [ ] Health gate wired to merge.js health checks
- [ ] Approval forwarding in index.js `/approve`
- [ ] Queue mirroring on triggers
- [ ] In-flight continuity on claim
- [ ] Peer-down wiring (wait for ticket Decision)
- [ ] Box reporting (wait for ticket Decision)
- [ ] Vitals enrichment and takeover notification
- [ ] Python tests for peer_care / box-report
- [ ] Integration tests for real HTTP race conditions
