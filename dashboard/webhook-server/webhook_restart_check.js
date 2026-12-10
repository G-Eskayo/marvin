import { spawn as nodeSpawn } from 'node:child_process'
import { homedir } from 'node:os'
import path from 'node:path'

// Restart the webhook-server process when its code or dependencies change. Similar to rebuild_check.js, this wakes
// the check script on code changes without caring about the repo — webhook_restart.py always targets ~/.agents.
// Throttled by minGapMs to avoid redundant checks from multiple GitHub events in rapid succession.

const VENV_PYTHON = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const WEBHOOK_RESTART_SCRIPT = path.join(homedir(), '.agents', 'lib', 'webhook_restart.py')
export const WEBHOOK_RESTART_CHECK_ARGS = [WEBHOOK_RESTART_SCRIPT]

// #998 review: a merge's end restarts the server only once it is idle. The merge queue's afterRun calls the trigger
// with mergeEnding=true after the post-merge jobs (restartAfterRun); it waits MERGE_QUIET_MS (restarted by each merge
// end, so a run of merges gets one check after the last) and then, if no merge or repo job is running (busy), spawns
// ONE check with --merge-ending. Busy then: nothing is spawned and nothing is retried; the merge that is running ends
// in its own afterRun and triggers again. One timer per merge end, never a poll.
export const MERGE_QUIET_MS = 30_000

export function createWebhookRestartCheckTrigger({ spawn = nodeSpawn, now = Date.now, minGapMs = 60_000, busy = () => false } = {}) {
  let last = -Infinity
  let quietTimer = null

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

  function stillBusy() {
    try { return Boolean(busy()) } catch { return true }   // can't tell: don't restart under a merge
  }

  return (mergeEnding = false) => {
    if (mergeEnding) {
      if (quietTimer) clearTimeout(quietTimer)
      quietTimer = setTimeout(() => {
        quietTimer = null
        if (stillBusy()) return
        last = now()
        doTrigger(true)
      }, MERGE_QUIET_MS)
      quietTimer.unref?.()
      return true
    }
    if (now() - last < minGapMs) return false
    last = now()
    return doTrigger(false)
  }
}

// The merge queue's afterRun, then a merge-ending check. The trigger throwing never replaces the after-run's result
// or error (design test 23).
export function restartAfterRun(afterRun, trigger) {
  return async (repo) => {
    try {
      return await afterRun(repo)
    } finally {
      try { trigger(true) } catch (e) { console.error(`[webhook-restart-check] trigger failed: ${String(e?.message || e)}`) }
    }
  }
}
