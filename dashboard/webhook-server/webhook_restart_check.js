import { spawn as nodeSpawn } from 'node:child_process'
import { homedir } from 'node:os'
import path from 'node:path'

// Restart the webhook-server process when its code or dependencies change. Similar to rebuild_check.js, this wakes
// the check script on code changes without caring about the repo — webhook_restart.py always targets ~/.agents.
// Throttled by minGapMs to avoid redundant checks from multiple GitHub events in rapid succession.

const VENV_PYTHON = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const WEBHOOK_RESTART_SCRIPT = path.join(homedir(), '.agents', 'lib', 'webhook_restart.py')
export const WEBHOOK_RESTART_CHECK_ARGS = [WEBHOOK_RESTART_SCRIPT]

// When a merge ends, the inflight entry may not be cleared yet (depends on timing).
// Schedule a follow-up check after the entry is definitely cleared.
const MERGE_ENDING_SETTLE_MS = 2000

export function createWebhookRestartCheckTrigger({ spawn = nodeSpawn, now = Date.now, minGapMs = 60_000 } = {}) {
  let last = -Infinity
  let scheduleTimer = null

  function doTrigger(mergeEnding = false) {
    const args = mergeEnding ? [WEBHOOK_RESTART_SCRIPT, '--merge-ending'] : [WEBHOOK_RESTART_SCRIPT]
    try {
      spawn(VENV_PYTHON, args, { detached: true, stdio: 'ignore' }).unref()
      return true
    } catch (e) {
      console.error(`[webhook-restart-check] could not start: ${String(e?.message || e)}`)
      return false
    }
  }

  return (mergeEnding = false) => {
    if (!mergeEnding && now() - last < minGapMs) return false
    last = now()

    // For merge-ending triggers, do an immediate check and schedule a follow-up after the settle window
    if (mergeEnding) {
      doTrigger(true)
      // Clear any pending timer and schedule a fresh one
      if (scheduleTimer) clearTimeout(scheduleTimer)
      scheduleTimer = setTimeout(() => {
        scheduleTimer = null
        doTrigger(false)
      }, MERGE_ENDING_SETTLE_MS)
      return true
    }

    return doTrigger(false)
  }
}
