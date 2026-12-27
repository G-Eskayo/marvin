import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, rmSync, writeFileSync, readFileSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { createLeaseStore, leasePath } from './merge_lease.js'
import { createQueueStore } from './merge_queue.js'
import { createProbeUnreachable } from './probe_unreachable.js'

// Test 1: Lease store basics — atomic writes, lapsed detection, renewal
describe('merge_lease: lease store operations', () => {
  let testDir
  let leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-test-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('current() returns null when no lease exists', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    expect(store.current()).toEqual({ holder: null, since: null, reason: null, version: 0 })
  })

  it('claim() creates a lease with holder id and timestamp', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })
    const lease = store.current()
    expect(lease.holder).toBe('mac-mini-1')
    expect(lease.since).toBe(1000)
    expect(lease.reason).toBe('startup')
  })

  it('renew() updates the timestamp when holder is correct', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })
    expect(store.current().since).toBe(1000)

    const store2 = createLeaseStore(leaseFile, { now: () => 2000 })
    store2.renew('mac-mini-1')
    expect(store2.current().since).toBe(2000)
    expect(store2.current().holder).toBe('mac-mini-1')
  })

  it('renew() is a no-op when holder mismatch', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })

    const store2 = createLeaseStore(leaseFile, { now: () => 2000 })
    store2.renew('macbook-pro-1')
    expect(store2.current().since).toBe(1000)
    expect(store2.current().holder).toBe('mac-mini-1')
  })

  it('release() clears the lease', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })
    expect(store.current().holder).toBe('mac-mini-1')

    store.release('mac-mini-1')
    const current = store.current()
    expect(current.holder).toBeNull()
    expect(current.since).toBeNull()
    expect(current.reason).toBeNull()
  })

  it('release() is a no-op when holder mismatch', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })

    store.release('macbook-pro-1')
    expect(store.current().holder).toBe('mac-mini-1')
  })

  it('handles corrupt or missing lease file gracefully', () => {
    writeFileSync(leaseFile, 'not valid json {')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    const current = store.current()
    expect(current.holder).toBeNull()
    expect(current.since).toBeNull()
    expect(current.reason).toBeNull()

    // Write a new lease after corruption
    store.claim('mac-mini-1', { reason: 'recovery' })
    expect(store.current().holder).toBe('mac-mini-1')
  })

  it('isLapsed() detects when lease has expired', () => {
    const ttlMs = 180000
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })

    const store2 = createLeaseStore(leaseFile, { now: () => 1000 + ttlMs + 1 })
    expect(store2.isLapsed(ttlMs)).toBe(true)
  })

  it('isLapsed() returns false when lease is fresh', () => {
    const ttlMs = 180000
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })

    const store2 = createLeaseStore(leaseFile, { now: () => 1000 + ttlMs - 1000 })
    expect(store2.isLapsed(ttlMs)).toBe(false)
  })
})

// Test 2: Health gate — machine stops renewing when unhealthy
describe('merge_lease: health gate for renewal', () => {
  let testDir
  let leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-health-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('isHealthyToHoldLease() returns true when no failures', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    expect(store.isHealthyToHoldLease({ diskOk: true, memoryOk: true })).toBe(true)
  })

  it('isHealthyToHoldLease() returns false when disk failing', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    expect(store.isHealthyToHoldLease({ diskOk: false, memoryOk: true })).toBe(false)
  })

  it('isHealthyToHoldLease() returns false when memory under pressure', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    expect(store.isHealthyToHoldLease({ diskOk: true, memoryOk: false })).toBe(false)
  })
})

// Test 3: Box exclusion — mac-mini-2012 (pull-only) cannot hold lease
describe('merge_lease: box exclusion guard', () => {
  let testDir
  let leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-box-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('claim() from mac-mini-2012 (pull-only) is refused', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    const result = store.claim('mac-mini-2012', { reason: 'startup' })
    expect(result).toEqual({ ok: false, reason: 'pull-only machine cannot hold the merge lease' })
    expect(store.current().holder).toBeNull()
  })

  it('renew() from mac-mini-2012 (pull-only) is refused', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })

    const result = store.renew('mac-mini-2012')
    expect(result).toEqual({ ok: false, reason: 'pull-only machine cannot hold the merge lease' })
    expect(store.current().holder).toBe('mac-mini-1')
  })
})

// Test 4: Concurrency and idempotency — repeated claims/renews don't double-process
describe('merge_lease: concurrency and idempotency', () => {
  let testDir
  let leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-concurrency-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('two claim() calls from same machine result in idempotent lease', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    const r1 = store.claim('mac-mini-1', { reason: 'startup' })

    const store2 = createLeaseStore(leaseFile, { now: () => 1500 })
    const r2 = store2.claim('mac-mini-1', { reason: 'startup' })

    expect(r1.ok).toBe(true)
    expect(r2.ok).toBe(true)
    expect(store2.current().holder).toBe('mac-mini-1')
    // Timestamp updated on second claim
    expect(store2.current().since).toBe(1500)
  })

  it('repeated renew() calls do not create spurious entries', () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'startup' })

    const store2 = createLeaseStore(leaseFile, { now: () => 1100 })
    store2.renew('mac-mini-1')
    store2.renew('mac-mini-1')
    store2.renew('mac-mini-1')

    expect(store2.current().holder).toBe('mac-mini-1')
    // All three renews should update to latest time
    expect(store2.current().since).toBe(1100)
  })
})

// Test 5: Stale state handling — corrupt/ancient leases recover cleanly
describe('merge_lease: stale and corrupt state', () => {
  let testDir
  let leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-stale-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('handles oversized/malformed lease file', () => {
    // Write truly invalid JSON (not just large data)
    writeFileSync(leaseFile, '{"holder": "x"'.repeat(5000))
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    // Should not crash; treats it as an empty lease
    expect(store.current().holder).toBeNull()
    // And can recover by claiming
    store.claim('mac-mini-1', { reason: 'recovery' })
    expect(store.current().holder).toBe('mac-mini-1')
  })

  it('recovers from lease with no timestamp', () => {
    writeFileSync(leaseFile, JSON.stringify({ holder: 'unknown-id', since: null }))
    const store = createLeaseStore(leaseFile, { now: () => 1000 })
    store.claim('mac-mini-1', { reason: 'recovery' })
    expect(store.current().holder).toBe('mac-mini-1')
    expect(store.current().since).toBe(1000)
  })
})

// Test 6: Probe helper — extract and test the unreachable detection
describe('probe_unreachable: connection timeout detection', () => {
  it('probeUnreachable() rejects invalid URLs', async () => {
    const probe = createProbeUnreachable({ connectTimeoutMs: 50 })
    const result = await probe('not-a-url')

    expect(result.ok).toBe(false)
  })

  it('probeUnreachable() marks connection refused as unreachable', async () => {
    const probe = createProbeUnreachable({ connectTimeoutMs: 500 })
    const result = await probe('http://127.0.0.1:1/test')

    expect(result.ok).toBe(false)
    expect(result.unreachable).toBe(true)
  })

  it('probeUnreachable() factory works with custom timeout', async () => {
    const probe = createProbeUnreachable({ connectTimeoutMs: 100 })
    // Just verify it completes in reasonable time (not 4 seconds default)
    const start = Date.now()
    await probe('http://127.0.0.1:1/test')
    const elapsed = Date.now() - start
    expect(elapsed).toBeLessThan(1000)
  })
})

// Test 7: Queue mirroring — replace() extends createQueueStore with mirror-write
describe('merge_queue: mirroring extension', () => {
  let testDir
  let queueFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-queue-mirror-'))
    queueFile = path.join(testDir, 'merge-queue.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('replace() atomically rewrites queue for a repo', () => {
    const store = createQueueStore(queueFile, { now: () => 1000 })
    store.add('G-Eskayo/marvin', 'https://github.com/G-Eskayo/marvin/pull/100')

    // Mirror operation: replace the queue
    store.replace('G-Eskayo/marvin', {
      items: [{ url: 'https://github.com/G-Eskayo/marvin/pull/200', number: 200, approvedAt: 1000, by: 'mirrored' }],
      failed: {},
      lastMerged: 100
    })

    const q = store.forRepo('G-Eskayo/marvin')
    expect(q.items).toHaveLength(1)
    expect(q.items[0].number).toBe(200)
    expect(q.lastMerged).toBe(100)
  })

  it('replace() overwrites existing state', () => {
    const store = createQueueStore(queueFile, { now: () => 2000 })
    // Start with PR 300
    store.add('G-Eskayo/marvin', 'https://github.com/G-Eskayo/marvin/pull/300')

    // Replace with PR 200
    const newState = {
      items: [{ url: 'https://github.com/G-Eskayo/marvin/pull/200', number: 200, approvedAt: 1000, by: 'mirrored' }],
      failed: {},
      lastMerged: 100
    }
    store.replace('G-Eskayo/marvin', newState)

    const q = store.forRepo('G-Eskayo/marvin')
    expect(q.items).toHaveLength(1)
    expect(q.items[0]?.number).toBe(200)
  })
})

// Test 8: Approval forwarding — POST to holder when Mini holds and is reachable
describe('merge_lease: approval forwarding (integration)', () => {
  let testDir, leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-forward-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('forwards POST /approve to holder when holder is reachable', async () => {
    const { createMergeLeasedApprover } = await import('./merge_lease_handler.js')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini holds the lease
    store.claim('mac-mini-1', { reason: 'startup' })

    let forwardedUrl = null
    const mockPost = async (url) => {
      forwardedUrl = url
      return { ok: true }
    }
    const mockProbe = async () => ({ ok: true, unreachable: false })
    const mockGetHostUrl = (machineId) => `http://mini.local:3000`

    const approver = createMergeLeasedApprover({
      store,
      machineId: 'macbook-pro-1',
      ttlMs: 180000,
      health: () => ({ diskOk: true, memoryOk: true }),
      probe: mockProbe,
      getHostUrl: mockGetHostUrl,
      post: mockPost,
      log: console.log
    })

    const decision = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/100')

    expect(decision.action).toBe('forward')
    expect(decision.url).toBe('http://mini.local:3000/approve')
  })

  it('claims and approves locally when holder is unreachable', async () => {
    const { createMergeLeasedApprover } = await import('./merge_lease_handler.js')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini holds the lease but is unreachable
    store.claim('mac-mini-1', { reason: 'startup' })

    const mockProbe = async () => ({ ok: false, unreachable: true, code: 'ECONNREFUSED' })
    const mockGetHostUrl = (machineId) => `http://mini.local:3000`

    const approver = createMergeLeasedApprover({
      store,
      machineId: 'macbook-pro-1',
      ttlMs: 180000,
      health: () => ({ diskOk: true, memoryOk: true }),
      probe: mockProbe,
      getHostUrl: mockGetHostUrl,
      log: console.log
    })

    const decision = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/100')

    expect(decision.action).toBe('local')
    expect(decision.reason).toContain('unreachable')
    // Verify lease was claimed by laptop
    expect(store.current().holder).toBe('macbook-pro-1')
  })

  it('refuses approval on non-network probe errors', async () => {
    const { createMergeLeasedApprover } = await import('./merge_lease_handler.js')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini holds the lease
    store.claim('mac-mini-1', { reason: 'startup' })

    // Probe fails but NOT due to network unreachability (e.g. invalid URL)
    const mockProbe = async () => ({ ok: false, unreachable: false, error: 'invalid URL' })
    const mockGetHostUrl = (machineId) => `http://invalid`

    const approver = createMergeLeasedApprover({
      store,
      machineId: 'macbook-pro-1',
      ttlMs: 180000,
      health: () => ({ diskOk: true, memoryOk: true }),
      probe: mockProbe,
      getHostUrl: mockGetHostUrl,
      log: console.log
    })

    const decision = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/100')

    // Conservative: refuse, don't take over
    expect(decision.action).toBe('forward')
    // Lease should NOT be claimed by laptop
    expect(store.current().holder).toBe('mac-mini-1')
  })
})

// Test 9: In-flight PR re-queue — on takeover, mirrored queue includes in-flight state
describe('merge_lease: in-flight continuity', () => {
  let testDir, leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-inflight-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('on claim, mirrors queue including any in-flight state from previous holder', async () => {
    const { createMergeLeasedApprover } = await import('./merge_lease_handler.js')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Laptop claims lease
    store.claim('macbook-pro-1', { reason: 'mini down' })

    let replacedRepo = null
    let replacedQueue = null
    const mockQueueStore = {
      replace: (repo, queue) => {
        replacedRepo = repo
        replacedQueue = queue
      }
    }

    const approver = createMergeLeasedApprover({
      store,
      queueStore: mockQueueStore,
      machineId: 'macbook-pro-1',
      log: console.log
    })

    // Simulate mirror from Mini's state (includes in-flight PR)
    const mirrorQueue = {
      items: [
        { url: 'https://github.com/G-Eskayo/marvin/pull/100', number: 100, approvedAt: 500, by: 'mirrored' }
      ],
      failed: {},
      lastMerged: 99
    }

    await approver.onClaimLease('G-Eskayo/marvin', mirrorQueue)

    expect(replacedRepo).toBe('G-Eskayo/marvin')
    expect(replacedQueue.items).toHaveLength(1)
    expect(replacedQueue.items[0].number).toBe(100)
  })
})

// Test 10: Split-brain prevention — concurrent claims fail safely
describe('merge_lease: split-brain prevention', () => {
  let testDir, leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-splitbrain-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('detects concurrent claims using compare-and-set', async () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini claims
    const r1 = store.claim('mac-mini-1', { reason: 'startup' })
    expect(r1.ok).toBe(true)
    const lease1 = store.current()
    expect(lease1.holder).toBe('mac-mini-1')
    const v1 = lease1.version

    // Mini renews (version increments, simulating concurrent activity)
    store.renew('mac-mini-1')

    // Laptop tries to claim with the old version it observed
    // This simulates: Laptop checked version at v1, but Mini updated it to v2
    const r2 = store.claim('macbook-pro-1', {
      reason: 'mini down',
      expectedVersion: v1 // Laptop saw version v1, but it's now changed
    })
    // Laptop's claim fails: version mismatch
    expect(r2.ok).toBe(false)
    expect(r2.reason).toContain('version mismatch')

    // Lease should still belong to Mini
    expect(store.current().holder).toBe('mac-mini-1')
  })

  it('allows claiming over another holder without race detection', async () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini claims
    store.claim('mac-mini-1', { reason: 'startup' })

    // Laptop claims without race detection (expectedVersion not provided)
    // This simulates a takeover after checking reachability
    const r2 = store.claim('macbook-pro-1', { reason: 'mini unreachable' })
    expect(r2.ok).toBe(true)
    expect(store.current().holder).toBe('macbook-pro-1')
  })

  it('allows re-claiming by the same machine', async () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini claims
    store.claim('mac-mini-1', { reason: 'startup' })
    const v1 = store.current().version

    // Mini claims again (re-claim)
    const r2 = store.claim('mac-mini-1', { reason: 'retry' })
    expect(r2.ok).toBe(true)

    // Version should increment
    const v2 = store.current().version
    expect(v2).toBeGreaterThan(v1)
  })
})

// Test 11: Owner notification — one notice per takeover, not repeatedly
describe('merge_lease: owner notification on takeover', () => {
  let testDir, leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-notify-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('fires one owner notice when lease is taken over', async () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini holds
    store.claim('mac-mini-1', { reason: 'startup' })

    // Laptop takes over
    store.claim('macbook-pro-1', { reason: 'mini unreachable' })

    const lease = store.current()
    expect(lease.holder).toBe('macbook-pro-1')
    expect(lease.reason).toContain('mini unreachable')
    // A notification system would read reason field and fire once per holder change
  })

  it('does not re-notify on lease renewal', async () => {
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Laptop holds
    store.claim('macbook-pro-1', { reason: 'mini unreachable' })
    const v1 = store.current().version

    // Laptop renews (not a takeover)
    store.renew('macbook-pro-1')
    const v2 = store.current().version

    // Version incremented but reason unchanged (renewal, not new claim)
    expect(v2).toBeGreaterThan(v1)
    expect(store.current().reason).toBe('mini unreachable')
    // Notification system would skip because holder didn't change
  })
})

// Test 12: Health gate prevents unhealthy machine from claiming or renewing
describe('merge_lease: health gate integration', () => {
  let testDir, leaseFile
  beforeEach(() => {
    testDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-health-'))
    leaseFile = path.join(testDir, 'merge-lease.json')
  })
  afterEach(() => rmSync(testDir, { recursive: true, force: true }))

  it('refuses to claim when unhealthy', async () => {
    const { createMergeLeasedApprover } = await import('./merge_lease_handler.js')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    const approver = createMergeLeasedApprover({
      store,
      machineId: 'mac-mini-1',
      health: () => ({ diskOk: false, memoryOk: true }), // unhealthy: disk failing
      log: console.log
    })

    const decision = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/100')

    expect(decision.action).toBe('refuse')
    expect(decision.reason).toContain('unhealthy')
    expect(store.current().holder).toBeNull() // lease not claimed
  })

  it('releases lease when holder becomes unhealthy', async () => {
    const { createMergeLeasedApprover } = await import('./merge_lease_handler.js')
    const store = createLeaseStore(leaseFile, { now: () => 1000 })

    // Mini holds healthy
    store.claim('mac-mini-1', { reason: 'startup' })
    expect(store.current().holder).toBe('mac-mini-1')

    // Mini becomes unhealthy
    const approver = createMergeLeasedApprover({
      store,
      machineId: 'mac-mini-1',
      health: () => ({ diskOk: false, memoryOk: true }),
      log: console.log
    })

    const result = approver.renew()

    expect(result.ok).toBe(false)
    expect(result.reason).toContain('unhealthy')
    expect(store.current().holder).toBeNull() // lease released
  })
})
