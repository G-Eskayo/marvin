import { execFile } from 'child_process'
import { homedir } from 'os'
import path from 'path'

const TTL_MS = 60_000
const PY = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const CLI = path.join(process.env.MARVIN_AGENTS_LIB || path.join(homedir(), '.agents', 'lib'), 'seal_beta_ingest.py')
let cache = null
let inflight = null

function defaultRun() {
  return new Promise((resolve, reject) =>
    execFile(PY, [CLI, 'dashboard'], { timeout: 30_000, maxBuffer: 10 * 1024 * 1024 }, (err, stdout) => (err ? reject(err) : resolve(stdout)))
  )
}

export function clearSealBetaCache() {
  cache = null
  inflight = null
}

export async function getSealBetaView({ run = defaultRun, now = Date.now() } = {}) {
  if (cache && now - cache.at < TTL_MS) return { view: cache.view, error: null }
  if (!inflight) {
    inflight = (async () => {
      try {
        const view = JSON.parse(await run())
        if (typeof view !== 'object' || !('summary' in view && 'status' in view && 'amber' in view && 'override' in view)) {
          throw new Error('not a dashboard view')
        }
        cache = { at: now, view }
        return { view, error: null }
      } catch (err) {
        const why = err instanceof SyntaxError || /not a dashboard view/.test(err.message) ? 'Could not read the dashboard view' : `Could not get dashboard: ${err.message}`
        return { view: cache?.view ?? null, error: why }
      } finally {
        inflight = null
      }
    })()
  }
  return inflight
}

export async function setSealBetaOverride(hours, { run } = {}) {
  if (hours !== null && (typeof hours !== 'number' || !Number.isInteger(hours))) {
    return { ok: false, error: 'hours must be an integer or null' }
  }
  const execRun = run || (() => new Promise((resolve, reject) =>
    execFile(PY, [CLI, 'set-override', hours === null ? 'null' : String(hours)], { timeout: 30_000 }, (err, stdout) => (err ? reject(err) : resolve(stdout)))
  ))
  try {
    await execRun()
    clearSealBetaCache()
    return { ok: true }
  } catch (err) {
    return { ok: false, error: err.message }
  }
}
