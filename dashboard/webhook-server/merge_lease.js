import { readFileSync, writeFileSync, mkdirSync, renameSync } from 'fs'
import os from 'os'
import path from 'path'

// The merge queue lease file: ~/.claude/logs/merge-lease.json. One real authority at a time
// (Mini or laptop) holds the lease to merge PRs. When the holder is unreachable or unhealthy,
// the other machine claims it, so the queue runs uninterrupted.
//
// Shape: { holder: "mac-mini-1" | "macbook-pro-1" | null, since: timestamp | null, reason: string }
// Atomic write via temp file + rename, same idiom as merge_queue.js and merge_progress.js.

export const leasePath = () => path.join(os.homedir(), '.claude', 'logs', 'merge-lease.json')

// Pull-only machine that must never hold the merge lease (ADR 0069).
const PULL_ONLY_MACHINES = new Set(['mac-mini-2012'])

export function createLeaseStore(file = leasePath(), { now = Date.now } = {}) {
  const read = () => {
    try {
      const v = JSON.parse(readFileSync(file, 'utf-8'))
      return v && typeof v === 'object' && !Array.isArray(v)
        ? {
          holder: v.holder || null,
          since: v.since || null,
          reason: v.reason || null,
          version: v.version || 0,
          lastGitHubPush: v.lastGitHubPush || 0
        }
        : { holder: null, since: null, reason: null, version: 0, lastGitHubPush: 0 }
    } catch {
      return { holder: null, since: null, reason: null, version: 0, lastGitHubPush: 0 }
    }
  }

  const write = (lease) => {
    mkdirSync(path.dirname(file), { recursive: true })
    const tmp = `${file}.${process.pid}.tmp`
    writeFileSync(tmp, JSON.stringify(lease, null, 1))
    renameSync(tmp, file)
  }

  const change = (fn) => {
    const lease = read()
    const result = fn(lease)
    write(lease)
    return result
  }

  return {
    current() {
      return read()
    },

    // Claim the lease on behalf of a machine. Only one machine holds it at a time.
    // Uses compare-and-set to prevent race conditions: expectedVersion prevents concurrent claims
    // from both succeeding when the lease state is stale.
    claim(ownerId, { reason = null, expectedVersion = null } = {}) {
      if (PULL_ONLY_MACHINES.has(ownerId)) {
        return { ok: false, reason: 'pull-only machine cannot hold the merge lease' }
      }
      return change((lease) => {
        // Compare-and-set: if we expected a specific version, only succeed if it matches.
        // This prevents concurrent claims when decision based on stale isLapsed() check.
        if (expectedVersion !== null && lease.version !== expectedVersion) {
          return { ok: false, reason: 'lease version mismatch (concurrent claim)' }
        }
        lease.holder = ownerId
        lease.since = now()
        lease.reason = String(reason || '')
        lease.version = (lease.version || 0) + 1
        return { ok: true }
      })
    },

    // Renew the lease timestamp if the holder matches. No-op if mismatch.
    renew(ownerId) {
      if (PULL_ONLY_MACHINES.has(ownerId)) {
        return { ok: false, reason: 'pull-only machine cannot hold the merge lease' }
      }
      return change((lease) => {
        if (lease.holder === ownerId) {
          lease.since = now()
          lease.version = (lease.version || 0) + 1
        }
        return { ok: true }
      })
    },

    // Release the lease if the holder matches. No-op if mismatch.
    release(ownerId) {
      return change((lease) => {
        if (lease.holder === ownerId) {
          lease.holder = null
          lease.since = null
          lease.reason = null
          lease.version = (lease.version || 0) + 1
        }
        return { ok: true }
      })
    },

    // Record a successful GitHub push to the ref. Used for throttling subsequent pushes.
    recordGitHubPush() {
      return change((lease) => {
        lease.lastGitHubPush = now()
        return { ok: true }
      })
    },

    // Check if the current lease has expired (no holder or holder's timestamp is too old).
    isLapsed(ttlMs) {
      const lease = read()
      if (!lease.holder || typeof lease.since !== 'number') return true
      return now() - lease.since > ttlMs
    },

    // Health gate: refuse to renew the lease if the machine reports being unhealthy.
    // Called by the holder before renewing. If false, the holder stops renewing and lets
    // the lease lapse, allowing the other machine to take over.
    isHealthyToHoldLease({ diskOk = true, memoryOk = true } = {}) {
      return diskOk && memoryOk
    }
  }
}
