import { execFile } from 'child_process'
import { homedir } from 'os'
import path from 'path'

// ETA for a queued ticket, from lib/eta.py queue_eta().
// Cache for a few seconds to avoid hammering the model.
const TTL_MS = 8000
const PY = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const CLI = path.join(homedir(), '.agents', 'lib', 'eta.py')
const cache = new Map()  // per-PR cache

function defaultRun(repo, number) {
  return new Promise((resolve, reject) =>
    execFile(PY, [CLI, `${repo}#${number}`], { timeout: 10000 }, (err, stdout) => (err ? reject(err) : resolve(stdout)))
  )
}

export function clearEtaCache() { cache.clear() }

export async function forPr(repo, number, { run = defaultRun, now = Date.now() } = {}) {
  const key = `${repo}#${number}`
  const cached = cache.get(key)
  if (cached && now - cached.at < TTL_MS) return cached.value

  let value
  try {
    value = JSON.parse(await run(repo, number))
  } catch (err) {
    value = { confident: false, reason: `Could not calculate ETA: ${err.message}` }
  }
  cache.set(key, { at: now, value })
  return value
}
