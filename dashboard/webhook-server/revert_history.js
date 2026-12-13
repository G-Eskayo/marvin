import { appendFileSync, mkdirSync, readFileSync } from 'fs'
import path from 'path'
import os from 'os'

// MR Review's revert tracking: append-only log of PRs reverted, mirroring merge_history.js.
// Used by mr_history.js to mark a row as reverted, so the UI shows reverted PRs distinctly.

const LOGS = () => path.join(os.homedir(), '.claude', 'logs')
export const defaultPaths = () => ({
  revertFile: path.join(LOGS(), 'revert-history.jsonl')
})

const PR_URL = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+$/

export function appendRevert(prUrl, reason = '', { file = defaultPaths().revertFile, now = () => new Date() } = {}) {
  try {
    mkdirSync(path.dirname(file), { recursive: true })
    appendFileSync(file, JSON.stringify({ t: now().toISOString(), pr_url: prUrl, reason: String(reason).slice(0, 200) }) + '\n')
  } catch { /* fail-soft */ }
}

function lines(file) {
  try {
    return readFileSync(file, 'utf-8').split('\n')
  } catch {
    return []
  }
}

function jsonLines(file) {
  const out = []
  for (const l of lines(file)) {
    if (!l.trim()) continue
    try {
      const v = JSON.parse(l)
      if (v && typeof v === 'object') out.push(v)
    } catch { /* skip */ }
  }
  return out
}

export function readRevertHistory(paths = defaultPaths()) {
  const reverts = []
  for (const r of jsonLines(paths.revertFile)) {
    if (PR_URL.test(r.pr_url || '') && r.t) reverts.push({ pr_url: r.pr_url, t: r.t, reason: r.reason || '' })
  }
  return reverts
}
