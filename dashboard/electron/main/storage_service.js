import { execFile } from 'child_process'
import { promisify } from 'util'
import { homedir } from 'os'
import { join, resolve } from 'path'
import { fileURLToPath } from 'url'

const execFileAsync = promisify(execFile)
const AGENTS_PYTHON = process.env.AGENTS_PYTHON || `${homedir()}/.agents/venv/bin/python`

function getRepoRoot() {
  if (process.env.REPO_ROOT) return process.env.REPO_ROOT
  const __dirname = resolve(fileURLToPath(import.meta.url), '..')
  return join(__dirname, '../..')
}

export async function getStorageStatus() {
  try {
    const { stdout } = await execFileAsync(AGENTS_PYTHON, [
      '-m', 'lib.storage_view'
    ], {
      cwd: getRepoRoot(),
      timeout: 30000,
      encoding: 'utf8'
    })
    return JSON.parse(stdout)
  } catch (err) {
    return {
      error: err.message || 'Failed to get storage status',
      machine: 'unknown',
      timestamp: new Date().toISOString(),
    }
  }
}

export async function restoreItem(itemId) {
  try {
    const { stdout } = await execFileAsync(AGENTS_PYTHON, [
      'lib/cold_store.py', 'drive', 'restore', itemId
    ], {
      cwd: getRepoRoot(),
      encoding: 'utf8'
    })
    return { success: true, path: stdout.trim() }
  } catch (err) {
    const stderr = err.stderr || err.message || ''
    return { success: false, error: stderr.slice(0, 500) }
  }
}

export async function pinItem(itemId, pinned = true) {
  const cmd = pinned ? 'pin' : 'unpin'
  try {
    const { stdout } = await execFileAsync(AGENTS_PYTHON, [
      'lib/cold_store.py', 'drive', cmd, itemId
    ], {
      cwd: getRepoRoot(),
      encoding: 'utf8'
    })
    return JSON.parse(stdout)
  } catch (err) {
    const stderr = err.stderr || err.message || ''
    return { error: stderr.slice(0, 500) }
  }
}
