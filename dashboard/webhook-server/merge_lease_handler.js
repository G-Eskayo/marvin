import { createProbeUnreachable, CONNECT_TIMEOUT_MS } from './probe_unreachable.js'

// Integration point for lease-aware approval handling. When an `/approve` request arrives,
// check the lease:
// - If we hold it and are healthy, approve locally.
// - If another machine holds it and is reachable, forward the request.
// - If the lease is lapsed or holder is unreachable, claim and approve locally.

export function createMergeLeasedApprover({
  store,                // merge_lease.js: createLeaseStore()
  queueStore,          // merge_queue.js: createQueueStore() (for mirror on claim)
  machineId,           // this machine's id (mac-mini-1 or macbook-pro-1)
  ttlMs = 180000,      // lease TTL in ms (decision: 60s, 180s, or 300s)
  health = () => ({ diskOk: true, memoryOk: true }), // health check fn
  probe = createProbeUnreachable(), // connection probe
  getHostUrl = null,   // fn(machineId) -> webhook URL for a machine
  post = null,         // fn(url, body) -> fetch POST, for forwarding
  log = () => {}       // logging
} = {}) {
  const assertHealthy = () => {
    const h = health()
    if (!store.isHealthyToHoldLease(h)) return false
    return true
  }

  return {
    // Before approving a PR: check lease and decide whether to approve locally or forward.
    // Returns { action: 'local'|'forward'|'refuse', url?, reason? }
    async decideApproval(prUrl) {
      const current = store.current()

      // No holder yet: check health before claiming.
      if (!current.holder) {
        if (!assertHealthy()) {
          return { action: 'refuse', reason: 'unhealthy, cannot claim lease' }
        }
        const result = store.claim(machineId, { reason: 'approval received' })
        if (!result.ok) return { action: 'refuse', reason: result.reason }
        return { action: 'local', reason: 'claimed (no prior holder)' }
      }

      // We hold it: approve if healthy, refuse if unhealthy.
      if (current.holder === machineId) {
        if (!assertHealthy()) {
          store.release(machineId)
          return { action: 'refuse', reason: 'holder is unhealthy' }
        }
        store.renew(machineId)
        return { action: 'local', reason: 'holder (healthy)' }
      }

      // Another machine holds it: check if it's still reachable. If not, claim and approve locally.
      const isLapsed = store.isLapsed(ttlMs)
      if (isLapsed) {
        if (!assertHealthy()) {
          return { action: 'refuse', reason: 'unhealthy, cannot claim expired lease' }
        }
        // Use compare-and-set: only claim if version matches (prevents concurrent claims)
        const result = store.claim(machineId, {
          reason: 'lease lapsed, claiming on approval',
          expectedVersion: current.version
        })
        if (!result.ok) return { action: 'refuse', reason: result.reason }
        return { action: 'local', reason: 'claimed (holder expired)' }
      }

      // Holder is live (not lapsed): probe it to check reachability.
      let holderUrl = null
      if (getHostUrl) {
        try { holderUrl = getHostUrl(current.holder) } catch {}
      }

      if (!holderUrl) {
        // We can't reach the holder's URL, so we don't know if it's alive.
        // Conservative: refuse and let the holder retry if it's really alive.
        return { action: 'refuse', reason: `cannot determine holder's address: ${current.holder}` }
      }

      const probeResult = await probe(`${holderUrl}/merge-queue`)
      // Only take over on actual network unreachability. Other errors (invalid URL, etc)
      // are handled conservatively by refusing, not claiming.
      if (probeResult.unreachable) {
        if (!assertHealthy()) {
          return { action: 'refuse', reason: 'unreachable but unhealthy, cannot claim' }
        }
        // Use compare-and-set: only claim if version matches (prevents concurrent claims)
        const result = store.claim(machineId, {
          reason: `holder ${current.holder} is unreachable`,
          expectedVersion: current.version
        })
        if (!result.ok) return { action: 'refuse', reason: result.reason }
        return { action: 'local', reason: 'claimed (holder unreachable)' }
      }

      // Holder is reachable: forward the approval to it.
      return { action: 'forward', url: `${holderUrl}/approve`, reason: `forwarding to holder ${current.holder}` }
    },

    // On lease claim, handle queue mirroring from the previous holder.
    // The mirrored queue already contains the in-flight state from the holder,
    // so we don't need to separately resume — the queue replace handles continuity.
    async onClaimLease(mirrorRepo, mirrorQueue) {
      const current = store.current()
      if (current.holder !== machineId) return // not our claim

      // Mirror the queue from the previous holder (if we know their state)
      if (queueStore && mirrorQueue) {
        log(`[merge-lease] mirroring queue for ${mirrorRepo}`)
        queueStore.replace(mirrorRepo, mirrorQueue)
      }
    },

    // Renew the lease (called on every trigger: Approve, GitHub ping, startup).
    renew() {
      if (store.current().holder !== machineId) return { ok: true } // not our lease
      if (!assertHealthy()) {
        store.release(machineId)
        return { ok: false, reason: 'released (unhealthy)' }
      }
      return store.renew(machineId)
    }
  }
}
