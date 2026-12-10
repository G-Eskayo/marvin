import { spawn as nodeSpawn } from 'node:child_process'
import { homedir } from 'node:os'
import { readFileSync } from 'node:fs'
import path from 'node:path'

// marvin#1247: start the webhook server restart check when code changes are detected,
// mirroring rebuild_check.js's pattern. lib/webhook_restart.py makes the actual decision
// (is the server behind origin/main, settled, no merge in flight, not recently attempted).
// This only wakes it. Detached, so restarting this server cannot kill the check.
// When the check is deferred (too fresh or merge in flight), webhook_restart.py writes
// a deferred retry timestamp; we bypass minGapMs when it's due, to retry after settle.

const VENV_PYTHON = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
export const WEBHOOK_RESTART_CHECK_ARGS = [path.join(homedir(), '.agents', 'lib', 'webhook_restart.py')]
const DEFERRED_RETRY_FILE = path.join(homedir(), '.claude', 'logs', 'webhook-restart-deferred')
const MARVIN_REPO = 'G-Eskayo/marvin'

function getDeferredRetryTime() {
  try {
    const content = readFileSync(DEFERRED_RETRY_FILE, 'utf-8').trim()
    return parseInt(content, 10)
  } catch {
    return null
  }
}

export function createWebhookRestartTrigger({ spawn = nodeSpawn, now = Date.now, minGapMs = 60_000 } = {}) {
  let last = -Infinity
  return (repo) => {
    if (repo !== MARVIN_REPO) return false

    const currentTime = now()
    const deferredRetryTimeSeconds = getDeferredRetryTime()

    // If a deferred retry is due, bypass minGapMs throttle.
    // webhook_restart.py writes the timestamp in epoch seconds; now() is in milliseconds.
    const isDeferredRetryDue = deferredRetryTimeSeconds && currentTime >= deferredRetryTimeSeconds * 1000

    if (!isDeferredRetryDue && currentTime - last < minGapMs) {
      return false // one merge is several GitHub events; one check is enough
    }

    last = currentTime
    try {
      spawn(VENV_PYTHON, WEBHOOK_RESTART_CHECK_ARGS, { detached: true, stdio: 'ignore' }).unref()
    } catch (e) {
      console.error(`[webhook-restart-check] could not start: ${String(e?.message || e)}`)
      return false
    }
    return true
  }
}
