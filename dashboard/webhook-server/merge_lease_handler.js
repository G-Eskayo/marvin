import { createProbeUnreachable, CONNECT_TIMEOUT_MS } from './probe_unreachable.js'

// Integration point for lease-aware approval handling. When an `/approve` request arrives,
// check the lease:
// - If we hold it and are healthy, approve locally.
// - If another machine holds it and is reachable, forward the request.
// - If the lease is lapsed or holder is unreachable, claim via GitHub ref (CAS authority) and approve locally.

export function createMergeLeasedApprover({
  store,                // merge_lease.js: createLeaseStore()
  githubRef,           // merge_lease_ref.js: createGithubLeaseRef() (for CAS authority at claim time)
  queueStore,          // merge_queue.js: createQueueStore() (for mirror on claim)
  machineId,           // this machine's id (mac-mini-1 or macbook-pro-1)
  ttlMs = 180000,      // lease TTL in ms (decision: 60s, 180s, or 300s)
  health = () => ({ diskOk: true, memoryOk: true }), // health check fn
  probe = createProbeUnreachable(), // connection probe
  getHostUrl = null,   // fn(machineId) -> webhook URL for a machine
  post = null,         // fn(url, body) -> fetch POST, for forwarding
  notify = null,       // fn(msg) -> notify owner of holder change
  log = () => {}       // logging
} = {}) {
  // Default notify to no-op
  const notifyFn = notify || (() => {})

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

      // No holder yet: check GitHub ref first; if there's a fresh holder there, forward to it.
      if (!current.holder) {
        // Check GitHub ref for a holder we might have missed locally
        if (githubRef) {
          const refState = await githubRef.read()
          if (refState && refState.holder && Date.now() - refState.since < ttlMs) {
            // Holder is still fresh on GitHub ref; try to forward to it
            const holderRef = refState.holder
            let holderUrl = null
            if (getHostUrl) {
              try { holderUrl = getHostUrl(holderRef) } catch {}
            }
            if (holderUrl) {
              // Forward the approval to the GitHub-ref holder
              return { action: 'forward', url: `${holderUrl}/approve`, reason: `forwarding to holder ${holderRef} (via GitHub ref)` }
            }
            // Can't reach the holder's URL, but it's fresh on GitHub; refuse and let it retry
            return { action: 'refuse', reason: `holder ${holderRef} is active on GitHub but unreachable` }
          }
        }

        if (!assertHealthy()) {
          return { action: 'refuse', reason: 'unhealthy, cannot claim lease' }
        }
        // Claim via GitHub ref (CAS authority)
        if (githubRef) {
          const refState = await githubRef.read()
          const casResult = await githubRef.casClaim(machineId, { version: refState?.version || 0 }, refState?.sha || '')
          if (casResult.ok) {
            // Record the claim in local cache for fast checks
            store.claim(machineId, { reason: 'approval received' })
            store.recordGitHubPush()
            return { action: 'local', reason: 'claimed (no prior holder, via GitHub)' }
          } else {
            return { action: 'refuse', reason: `failed to claim on GitHub: ${casResult.reason}` }
          }
        } else {
          // Fallback to local claim if no GitHub ref
          const result = store.claim(machineId, { reason: 'approval received' })
          if (!result.ok) return { action: 'refuse', reason: result.reason }
          return { action: 'local', reason: 'claimed (no prior holder)' }
        }
      }

      // We hold it: verify against the GitHub ref first to prevent split-brain.
      if (current.holder === machineId) {
        // Verify the GitHub ref agrees we still hold it (or it's fresh enough)
        if (githubRef) {
          const refState = await githubRef.read()
          if (refState && refState.holder !== machineId) {
            // Another machine took over via the GitHub ref; we're stale locally
            store.release(machineId)
            return { action: 'refuse', reason: 'lease taken over on GitHub' }
          }
          if (!refState || (refState.holder === machineId && Date.now() - refState.since >= ttlMs)) {
            // Ref lapsed or missing; try to renew our claim
            const casResult = await githubRef.casClaim(machineId, { version: refState?.version || 0 }, refState?.sha || '')
            if (!casResult.ok) {
              store.release(machineId)
              return { action: 'refuse', reason: 'failed to renew lease on GitHub' }
            }
            store.recordGitHubPush()
          }
        }

        if (!assertHealthy()) {
          store.release(machineId)
          return { action: 'refuse', reason: 'holder is unhealthy' }
        }
        store.renew(machineId)
        return { action: 'local', reason: 'holder (healthy)' }
      }

      // Another machine holds it: probe first, then decide.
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

      // Check if lease has lapsed while we were probing
      const isLapsed = store.isLapsed(ttlMs)

      // Probe error handling (order: non-network error first, then unreachable, then success)
      if (probeResult.ok === false && probeResult.unreachable === false) {
        // Non-network error (invalid URL, error-after-started, etc): refuse, don't forward or claim
        return { action: 'refuse', reason: 'probe error (non-network), cannot forward' }
      }

      // If holder is unreachable OR lease lapsed, try to claim via GitHub ref
      if (probeResult.unreachable || isLapsed) {
        if (!assertHealthy()) {
          return { action: 'refuse', reason: 'unreachable but unhealthy, cannot claim' }
        }
        // Claim via GitHub ref (CAS authority)
        if (githubRef) {
          const refState = await githubRef.read()
          // Check if the GitHub ref still shows this holder as fresh
          if (refState && refState.holder === current.holder && Date.now() - refState.since < ttlMs) {
            return { action: 'refuse', reason: `holder ${current.holder} is still active on GitHub` }
          }
          const casResult = await githubRef.casClaim(machineId, { version: refState?.version || 0 }, refState?.sha || '')
          if (casResult.ok) {
            store.claim(machineId, { reason: `takeover from ${current.holder}` })
            store.recordGitHubPush()
            return { action: 'local', reason: `claimed (holder unreachable, via GitHub)` }
          } else {
            return { action: 'refuse', reason: `failed to claim on GitHub: ${casResult.reason}` }
          }
        } else {
          // Fallback to local CAS claim if no GitHub ref
          const result = store.claim(machineId, {
            reason: `holder ${current.holder} is unreachable`,
            expectedVersion: current.version
          })
          if (!result.ok) return { action: 'refuse', reason: result.reason }
          return { action: 'local', reason: 'claimed (holder unreachable)' }
        }
      }

      // Holder is reachable: forward the approval to it.
      return { action: 'forward', url: `${holderUrl}/approve`, reason: `forwarding to holder ${current.holder}` }
    },

    // On lease claim, handle queue mirroring and notifications.
    async onClaimLease(mirrorRepo, mirrorQueue, mirrorInflightUrl = null) {
      const current = store.current()
      if (current.holder !== machineId) return // not our claim

      const previousHolder = mirrorQueue?.holder
      let holderChanged = false

      // Mirror the queue from the previous holder
      if (queueStore && mirrorQueue) {
        log(`[merge-lease] mirroring queue for ${mirrorRepo}`)
        queueStore.replace(mirrorRepo, mirrorQueue)

        // If there's an in-flight PR URL, resume from it
        if (mirrorInflightUrl) {
          log(`[merge-lease] resuming in-flight PR: ${mirrorInflightUrl}`)
          queueStore.resume(mirrorRepo, mirrorInflightUrl)
        }

        // Notify if holder actually changed
        if (previousHolder !== machineId) {
          holderChanged = true
        }
      }

      // Notify exactly once if holder actually changed
      if (holderChanged) {
        notifyFn(`Merge now running on ${machineId} (took over from ${previousHolder})`)
      }
    },

    // Renew the lease (called on every trigger: Approve, GitHub ping, startup).
    async renew() {
      if (store.current().holder !== machineId) return { ok: true } // not our lease
      if (!assertHealthy()) {
        store.release(machineId)
        return { ok: false, reason: 'released (unhealthy)' }
      }

      // Throttle GitHub pushes: only push if more than ttlMs/3 has elapsed since last push
      if (githubRef) {
        const current = store.current()
        const timeSinceLastPush = Date.now() - (current.lastGitHubPush || 0)
        if (timeSinceLastPush > ttlMs / 3) {
          // Push to GitHub to renew the authority ref
          const refState = await githubRef.read()
          const casResult = await githubRef.casClaim(machineId, { version: refState?.version || 0 }, refState?.sha || '')
          if (casResult.ok) {
            store.recordGitHubPush()
            log(`[merge-lease] renewed GitHub ref (${timeSinceLastPush}ms since last push)`)
          } else {
            log(`[merge-lease] failed to renew GitHub ref: ${casResult.reason}`)
          }
        }
      }

      return store.renew(machineId)
    }
  }
}
