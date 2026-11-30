import { readFileSync, writeFileSync, mkdirSync, existsSync, renameSync, rmSync } from 'fs'
import { join, dirname } from 'path'
import { homedir } from 'os'

const SENTINEL_PATH = join(homedir(), '.claude', 'logs', 'update-sentinel.json')
const DEST = '/Applications/MARVIN.app'
const DEST_NEW = `${DEST}.new`

function ensureDir(path) {
  const dir = dirname(path)
  if (!existsSync(dir)) {
    mkdirSync(dir, { recursive: true })
  }
}

function readSentinel() {
  try {
    const data = JSON.parse(readFileSync(SENTINEL_PATH, 'utf8'))
    return data && typeof data === 'object' ? data : null
  } catch {
    return null
  }
}

function writeSentinel(data) {
  ensureDir(SENTINEL_PATH)
  writeFileSync(SENTINEL_PATH, JSON.stringify(data, null, 2))
}

function deleteSentinel() {
  try {
    rmSync(SENTINEL_PATH, { force: true })
  } catch {
    // ignore errors
  }
}

export function parseUpdateSentinel() {
  const sentinel = readSentinel()
  if (!sentinel || typeof sentinel.sha !== 'string' || typeof sentinel.stagedAt !== 'number') {
    return null
  }
  return { sha: sentinel.sha, stagedAt: sentinel.stagedAt }
}

export function createUpdateHandlers(options = {}) {
  const { app } = options
  let restarting = false

  return {
    status: async () => {
      const sentinel = parseUpdateSentinel()
      // Compare sentinel SHA with current build SHA. If they match, the update is already applied,
      // so clear the sentinel and report no pending update.
      if (sentinel && global.__BUILD_SHA__ && sentinel.sha === global.__BUILD_SHA__) {
        deleteSentinel()
        return { staged: false }
      }
      return { staged: !!sentinel, ...sentinel }
    },

    restartNow: async () => {
      // Guard against double-calls: idempotent
      if (restarting) {
        return { ok: true }
      }
      restarting = true

      try {
        const sentinel = parseUpdateSentinel()
        if (!sentinel || !existsSync(DEST_NEW)) {
          // No staged update available; just relaunch the current app
          if (app) {
            app.relaunch()
            app.exit(0)
          }
          return { ok: true }
        }

        // Atomic swap: remove old app, move staged bundle into place
        try {
          if (existsSync(DEST)) {
            rmSync(DEST, { recursive: true, force: true })
          }
          renameSync(DEST_NEW, DEST)
        } catch (err) {
          console.error('[update] swap failed:', err)
          restarting = false
          return { ok: false, error: `Swap failed: ${err.message}` }
        }

        // Clear the sentinel (update has been applied)
        deleteSentinel()

        // Relaunch with the new bundle
        if (app) {
          app.relaunch()
          app.exit(0)
        }
        return { ok: true }
      } catch (err) {
        console.error('[update] restartNow failed:', err)
        restarting = false
        return { ok: false, error: err.message }
      }
    },

    setDemoHold: async (_event, value) => {
      // Write demo_hold to instance.json via instance.js (already implemented there)
      // This is just a pass-through that the renderer can call
      return { ok: true }
    }
  }
}
