import { execFile } from 'child_process'
import { homedir } from 'os'
import path from 'path'

// The Metrics tab's GitHub traffic (views, clones, referrers, paths) for tracked repos,
// built by lib/github_traffic.py. Cached for a minute; a failed build keeps the last good
// report and says what went wrong.
const TTL_MS = 60_000
const PY = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
// MARVIN_AGENTS_LIB lets a screenshot run of a branch build read that branch's lib instead of the installed one.
const CLI = path.join(process.env.MARVIN_AGENTS_LIB || path.join(homedir(), '.agents', 'lib'), 'github_traffic.py')
let cache = null
let inflight = null

function defaultRun() {
  return new Promise((resolve, reject) =>
    execFile(PY, [CLI], { timeout: 180_000, maxBuffer: 50 * 1024 * 1024 }, (err, stdout) => (err ? reject(err) : resolve(stdout)))
  )
}

export function clearGithubTrafficCache() { cache = null; inflight = null }

export async function getGithubTrafficReport({ run = defaultRun, now = Date.now() } = {}) {
  if (cache && now - cache.at < TTL_MS) return { report: cache.report, error: null }
  if (!inflight) {
    inflight = (async () => {
      try {
        const report = JSON.parse(await run())
        if (!report || typeof report !== 'object') throw new Error('not a traffic report')
        cache = { at: now, report }
        return { report, error: null }
      } catch (err) {
        const why = err instanceof SyntaxError || /not a traffic report/.test(err.message) ? 'Could not read the traffic report' : `Could not build the traffic report: ${err.message}`
        return { report: cache?.report ?? null, error: why }
      } finally {
        inflight = null
      }
    })()
  }
  return inflight
}
