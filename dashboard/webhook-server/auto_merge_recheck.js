// marvin#343 (ADR 0064): the merge server's half of the auto-merge executor. The executor (lib/auto_merge_executor.py)
// queues one eligible PR with by 'auto'; right before the queue merges it, this asks the executor again on the PR as
// GitHub has it now (a new push, main going red, the switch going off). Anything but a clear yes drops it. The owner's
// own Approves never pass through here. Core (config/auto_merge.json): changing it always waits for the owner.
import { execFile } from 'child_process'
import path from 'path'

const HERE = path.dirname(new URL(import.meta.url).pathname)
const LIB = path.resolve(HERE, '..', '..', 'lib')
const DEFAULTS = { exec: execFile, python: path.resolve(LIB, '..', 'venv', 'bin', 'python'), script: path.join(LIB, 'auto_merge_executor.py') }

export function recheckAuto(url, { exec = DEFAULTS.exec, python = DEFAULTS.python, script = DEFAULTS.script } = {}) {
  return new Promise((resolve) => {
    try {
      exec(python, [script, 'recheck', url], { timeout: 120_000 }, (err, stdout) => {
        const why = String(stdout || '').trim().split('\n').pop() || ''
        if (!err) return resolve({ ok: true, why: why || 'eligible' })
        resolve({ ok: false, why: why || `the re-check could not run (${String(err.message || err).slice(0, 120)})` })
      })
    } catch (e) {
      resolve({ ok: false, why: `the re-check could not run (${String(e?.message || e).slice(0, 120)})` })
    }
  })
}

// One queued merge: `item` is the queue's entry ({ by }). Returns runMerge's { status, body }.
export async function runQueued(url, item, { recheck = recheckAuto, merge }) {
  if (item?.by === 'auto') {
    const r = await recheck(url)
    if (!r.ok) return { status: 409, body: { code: 'AUTO_RECHECK', message: r.why } }
    return merge(url, 'auto')
  }
  return merge(url, 'you')
}
