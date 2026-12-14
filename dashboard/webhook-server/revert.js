// marvin#344 (ADR 0064): one-click revert from dashboard. Shells out to auto_merge_executor.py revert/dependents.
// The executor (lib/auto_merge_executor.py) handles the full flow: revert PR, trust-ramp, shadow, ticket send-back.
import { execFile } from 'child_process'
import path from 'path'

const HERE = path.dirname(new URL(import.meta.url).pathname)
const LIB = path.resolve(HERE, '..', '..', 'lib')
const DEFAULTS = { exec: execFile, python: path.resolve(LIB, '..', 'venv', 'bin', 'python'), script: path.join(LIB, 'auto_merge_executor.py') }

export function revertPr(url, reason = null, { exec = DEFAULTS.exec, python = DEFAULTS.python, script = DEFAULTS.script } = {}) {
  return new Promise((resolve) => {
    try {
      const args = [script, 'revert', url]
      if (reason) {
        args.push('--reason', reason)
      }
      exec(python, args, { timeout: 300_000 }, (err, stdout) => {
        const message = String(stdout || '').trim().split('\n').pop() || ''
        if (!err) return resolve({ status: 200, body: { success: true, message } })
        resolve({ status: 500, body: { success: false, message: message || `revert failed: ${String(err.message || err).slice(0, 200)}` } })
      })
    } catch (e) {
      resolve({ status: 500, body: { success: false, message: `could not run revert: ${String(e?.message || e).slice(0, 200)}` } })
    }
  })
}

export function getDependents(url, { exec = DEFAULTS.exec, python = DEFAULTS.python, script = DEFAULTS.script } = {}) {
  return new Promise((resolve) => {
    try {
      exec(python, [script, 'dependents', url], { timeout: 60_000 }, (err, stdout) => {
        try {
          const dependents = JSON.parse(String(stdout || '[]'))
          if (!err) return resolve({ status: 200, body: { dependents } })
          resolve({ status: 500, body: { dependents: [], error: String(err.message || err).slice(0, 200) } })
        } catch (parseErr) {
          resolve({ status: 500, body: { dependents: [], error: `could not parse dependents: ${String(parseErr).slice(0, 200)}` } })
        }
      })
    } catch (e) {
      resolve({ status: 500, body: { dependents: [], error: `could not run dependents: ${String(e?.message || e).slice(0, 200)}` } })
    }
  })
}
