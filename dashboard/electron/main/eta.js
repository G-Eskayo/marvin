import { execFile } from 'child_process'
import { homedir } from 'os'
import path from 'path'

// ETA estimation for tickets in the queue or running. Cached for 60s.
// Calls lib/eta.py estimate_ticket for each item.
const TTL_MS = 60000
const PY = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const CLI = path.join(homedir(), '.agents', 'lib', 'eta.py')
let cache = null

function defaultRun(number, repo) {
  const args = [CLI, String(number)]
  if (repo) args.push('--repo', repo)
  return new Promise((resolve, reject) =>
    execFile(PY, args, { timeout: 30000 }, (err, stdout) => (err ? reject(err) : resolve(stdout)))
  )
}

export function clearEtaCache() { cache = null }

export async function getEta(item, { run = defaultRun, now = Date.now() } = {}) {
  const repo = item.repo || 'G-Eskayo/marvin'
  const key = `${repo}#${item.number}`

  if (cache && cache[key] && now - cache[key].at < TTL_MS) return cache[key].value

  let value
  try {
    const r = JSON.parse(await run(item.number, repo))
    value = {
      start_ms: r.start_ms,
      build_ms: r.build_ms,
      review_ms: r.review_ms,
      total_ms: r.total_ms,
      confidence: r.confidence,
      at_stage: r.at_stage,
      notes: r.notes || [],
      error: null
    }
  } catch (err) {
    value = {
      start_ms: null,
      build_ms: null,
      review_ms: null,
      total_ms: null,
      confidence: 'no-data',
      at_stage: 'unknown',
      notes: [],
      error: err.message
    }
  }

  if (!cache) cache = {}
  cache[key] = { at: now, value }
  return value
}
