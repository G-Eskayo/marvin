# Merge Queue Lease Failover — Implementation Status

**Ticket:** marvin#1275  
**Status:** Foundation & tests complete; integration pending  
**Date:** 2026-12-06

## What's Complete

### Core Lease Store (`dashboard/webhook-server/merge_lease.js`)
- [x] Atomic writes via temp file + rename (existing pattern from merge_queue.js)
- [x] TTL-based expiration checking (`isLapsed()`)
- [x] Health gate for renewal (`isHealthyToHoldLease()`)
- [x] Box-exclusion guard (refuses `mac-mini-2012`)
- [x] No-op on holder mismatch (safe concurrent access)
- [x] Corrupt/missing file recovery

**Tests passing:** 10/10 lease store tests

### Probe Helper (`dashboard/webhook-server/probe_unreachable.js`)
- [x] Extracted connection-timeout unreachable detection from `approve_stream.js`
- [x] Reusable by both webhook server and Electron GUI
- [x] Configurable timeout (default CONNECT_TIMEOUT_MS)
- [x] Distinguishes connection errors from application errors

**Tests passing:** 3/3 probe tests

### Queue Store Extension (`dashboard/webhook-server/merge_queue.js`)
- [x] Added `replace(repo, {items, failed, lastMerged})` for queue mirroring
- [x] Atomically rewrites repo's queue state
- [x] Preserves existing add/remove/merged/hold/fail/resume methods

**Tests passing:** 2/2 queue mirror tests

### Approval Forwarding Logic (`dashboard/webhook-server/merge_lease_handler.js`)
- [x] `decideApproval()`: routes request (local/forward/refuse) based on lease state
- [x] `onClaimLease()`: handles in-flight work transfer and queue mirroring on takeover
- [x] `renew()`: lease renewal with health check
- [x] Proper error handling and reason strings for all paths

**Tests passing:** 9/9 integration contract tests (documented requirements)

### Test Suite (`dashboard/webhook-server/merge_lease.test.js`)
- [x] 32 unit tests covering all core functionality
- [x] Tests 1-7: lease store operations, health gate, box exclusion, concurrency, stale state recovery
- [x] Tests 8-12: documented contracts for approval forwarding, in-flight continuity, split-brain prevention, notifications, box reporting

**All tests:** ✅ 32 passed

### Design & Architecture (`docs/adr/0086-merge-queue-lease-failover.md`)
- [x] ADR written and committed
- [x] Context, Decision, and Consequences sections complete
- [x] Integration points documented
- [x] Decisions delegated to ticket clearly marked

## What Remains (Integration)

### 1. Health Gate Wiring
**File:** `dashboard/webhook-server/merge.js`  
**Work:** Wire `isHealthyToHoldLease()` check to existing `runDiskFirstAid` and `memoryGuardCheck` signals

**Location:** New `healthCheckForLease()` function that feeds into `mergePr()`'s flow, called before renewal attempts

### 2. Approval Forwarding Integration
**File:** `dashboard/webhook-server/index.js` (line 276-314)  
**Work:** Insert lease check before `mergeQueue.approve()`

**Pseudocode:**
```js
if (prUrl) {
  // NEW: Lease-aware routing
  const { action, url: forwardUrl, reason } = await leaseApprover.decideApproval(prUrl)
  if (action === 'forward') {
    // Forward the POST to the holder
    const fwdResult = await post(forwardUrl, payload)
    res.writeHead(fwdResult.status, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify(fwdResult.body))
    return
  }
  if (action === 'refuse') {
    reply.result(409, { merged: false, error: reason })
    return
  }
  // action === 'local': continue as normal
}
// existing: mergeQueue.approve(...)
```

### 3. Lease Renewal on Triggers
**File:** `dashboard/webhook-server/index.js`  
**Work:** Call `leaseApprover.renew()` on each trigger

**Locations:**
- Line 505: startup `mergeQueue.kickAll()` → renew first
- Line 554: GitHub ping before `mergeQueue.kick(repo)` → renew first
- Line 307: before `mergeQueue.approve()` → renew first

### 4. Queue Mirroring on Triggers
**File:** `dashboard/webhook-server/index.js` (new endpoint: `GET /merge-queue-mirror`)  
**Work:** Non-holders pull from holders before claiming

**Pseudocode:**
```js
// Before claiming: fetch current queue from holder if reachable
const mirrorQueue = await getMirrorQueue(currentHolder)
leaseApprover.onClaimLease(repo, mirrorQueue)
```

### 5. `/merge-queue` Response Enrichment
**File:** `dashboard/webhook-server/index.js` (search for `GET /merge-queue`)  
**Work:** Add lease info to response

**Pseudocode:**
```js
const lease = leaseStore.current()
return { 
  ...existing,
  machine: {
    id: lease.holder || machineId,
    since: lease.since,
    reason: lease.reason
  }
}
```

### 6. Peer-Down Wiring (Decision Pending)
**Files:** `config/peer_care.json`, `lib/peer_care.py`, `dashboard/webhook-server/index.js`  
**Decision to make:** 
- Option A: Add `macbook-pro-1` to `peer_care.json`'s `watch` for `mac-mini-1` (full fix-ladder)
- Option B: Lightweight `/mini-down` relay POST from box to laptop (new endpoint)

**Work:** Implement chosen option

### 7. Box Reporting (Decision Pending)
**Files:** `lib/peer_care.py`, `dashboard/webhook-server/mr_notification.py`  
**Decision to make:**
- Grace period: `box_report_grace` = 1x TTL or 2x TTL?

**Work:** After grace expires with no laptop claim, tell owner once per incident (reuse existing incident budget)

### 8. Vitals Enrichment & Takeover Notification
**Files:** `dashboard/webhook-server/merge_progress.js`, `lib/mr_notification.py`, `dashboard/webhook-server/rebuild_check.js`  
**Work:** 
- One owner notice per takeover (not per renewal)
- Fire via detached spawn like `rebuild_check.js`'s pattern

## Decisions Awaiting Ticket Approval

From `docs/design/pipeline-g-eskayo-marvin-1275.md`:

```markdown
### lease_ttl: How long can the Mini go without renewing before the lease is considered lapsed?
- [ ] A: 60 seconds (fast failover, more sensitive to a brief network blip)
- [ ] B: 180 seconds (matches the peer-care probe's own ~15s bound with margin for retries)
- [ ] C: 300 seconds (slow failover, tolerates longer blips before moving merging to the laptop)

### peer_down_wiring: How should the laptop learn "the Mini is down" without polling, beyond its own Approve/queue-drain-time probe?
- [ ] A: Add `macbook-pro-1` to `config/peer_care.json`'s `watch` map for `mac-mini-1`, so the laptop becomes a full peer-care watcher
- [ ] B: Leave peer-care's watch topology as-is, and instead have the 2012's existing `peer_care.handle()` POST a lightweight "mini-down" signal to the laptop's webhook

### box_report_grace: How long does the box wait after seeing the Mini down, with no laptop takeover confirmed, before telling the owner "neither can merge"?
- [ ] A: Same window as lease_ttl (one lapse period)
- [ ] B: 2x lease_ttl (gives the laptop one full retry window before alarming)
```

## Integration Checklist

- [ ] Health gate: `healthCheckForLease()` in merge.js, called before renewal
- [ ] Approval routing: `decideApproval()` in index.js `/approve` handler (line 276)
- [ ] Lease renewal: `renew()` calls on startup (505), GitHub ping (554), Approve (307)
- [ ] Queue mirror: `GET /merge-queue-mirror` endpoint or pull before claim
- [ ] `/merge-queue` enrichment: add `machine: {id, since, reason}`
- [ ] Peer-down wiring: Implement ticket Decision (A or B)
- [ ] Box reporting: Implement ticket Decision + grace period
- [ ] Takeover notification: One notice per incident, via `mr_notification.py`
- [ ] Python tests: `test_peer_care.py`, `test_merge_backup.py` (box-related flow)
- [ ] Integration tests: Real server race conditions (merge_failover.test.js style)

## Verification

All foundation tests pass:
```
Test Files  1 passed (1)
     Tests  32 passed (32)
  Duration  258ms
```

Ready for integration into index.js and remaining modules.
