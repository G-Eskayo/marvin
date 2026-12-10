import { execFile } from 'child_process'
import { promisify } from 'util'
import { homedir } from 'os'
import { join } from 'path'

const execFileAsync = promisify(execFile)
const AGENTS_PYTHON = process.env.AGENTS_PYTHON || `${homedir()}/.agents/venv/bin/python`

// The MARVIN repo the Python tools live in. #1611 review: this used to be two folders above this file, which is the
// dashboard folder (and out/ when bundled), so `-m lib.storage_view` and lib/cold_store.py were never found. Same root
// the other main-process services use (health.js AGENTS_REPO).
export function defaultRepoRoot() {
  return process.env.REPO_ROOT || join(homedir(), '.agents')
}

// A tool's stdout as JSON: the whole output (the snapshot is indented), else its last non-empty line: progress lines before it (cold_store's `say`) never turn a
// success into a parse error. Throws when no line parses.
export function lastJsonLine(stdout) {
  const text = String(stdout || '').trim()
  try { return JSON.parse(text) } catch { /* progress lines before it: try the last line alone */ }
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    try { return JSON.parse(lines[i]) } catch { /* not this line */ }
  }
  throw new Error('no JSON line in the output')
}

const lastLine = (stdout) => String(stdout || '').split('\n').map((l) => l.trim()).filter(Boolean).pop() || ''

export function makeStorageService({ run = execFileAsync, repoRoot = defaultRepoRoot(), python = AGENTS_PYTHON } = {}) {
  const opts = (extra = {}) => ({ cwd: repoRoot, encoding: 'utf8', ...extra })
  const errText = (err) => String(err?.stderr || err?.message || '').slice(0, 500)
  return {
    async getStorageStatus() {
      try {
        const { stdout } = await run(python, ['-m', 'lib.storage_view'], opts({ timeout: 30000 }))
        return lastJsonLine(stdout)
      } catch (err) {
        return { error: errText(err) || 'Failed to get storage status', machine: 'unknown', timestamp: new Date().toISOString() }
      }
    },
    async restoreItem(itemId) {
      try {
        const { stdout } = await run(python, ['lib/cold_store.py', 'drive', 'restore', itemId], opts())
        return { success: true, path: lastLine(stdout) }
      } catch (err) {
        return { success: false, error: errText(err) }
      }
    },
    async pinItem(itemId, pinned = true) {
      try {
        const { stdout } = await run(python, ['lib/cold_store.py', 'drive', pinned ? 'pin' : 'unpin', itemId], opts())
        return lastJsonLine(stdout)
      } catch (err) {
        return { error: errText(err) }
      }
    }
  }
}

const service = makeStorageService()
export const getStorageStatus = () => service.getStorageStatus()
export const restoreItem = (itemId) => service.restoreItem(itemId)
export const pinItem = (itemId, pinned = true) => service.pinItem(itemId, pinned)
