import { readFileSync } from 'fs'
import os from 'os'
import path from 'path'
import { fileURLToPath } from 'url'
import { enrichForOrder, mainStateFrom } from './merge_order.js'
import { gateCheckNames, ciState, requiredCheckNames } from './ci_status.js'
import { readRebaseStatus } from './rebase_status.js'
import { engineRepo, owner } from '../electron/main/instance.js'

// What the merge queue reads to decide (marvin#231), all from what MARVIN already records; nothing new is measured:
//   - the repo's open PRs and open tickets (two gh calls per decision, only for a repo with something queued)
//   - answered-but-unbuilt Decisions: lib/owner_decisions.py `waiting --json` (one GraphQL call for every repo),
//     kept here and refreshed on triggers, single flight
//   - main's health: CI's main-red ticket (lib/main_red.py) and ~/.claude/logs/main-health.json (lib/main_health.py)
//   - conflict repairs that failed on a commit: ~/.claude/logs/conflict-repair.json (lib/conflict_repair.py)
//   - the post-merge conflict check (#225): pr-rebase-status.json
// Paths are worked out from os.homedir() at call time, so tests with a temp HOME never touch the real logs.

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..', '..')
const OWNER_DECISIONS = path.join(ROOT, 'lib', 'owner_decisions.py')
const PROFILE_SCRIPT = path.join(ROOT, 'lib', 'project_profile.py')
const VENV_PYTHON = path.join(ROOT, 'venv', 'bin', 'python')

const logs = () => path.join(os.homedir(), '.claude', 'logs')
const readJson = (file, fallback) => { try { return JSON.parse(readFileSync(file, 'utf-8')) } catch { return fallback } }
export const readMainHealth = () => readJson(path.join(logs(), 'main-health.json'), null)
export const readRepairFailures = () => {
  const all = readJson(path.join(logs(), 'conflict-repair.json'), {})
  const out = {}
  for (const [k, v] of Object.entries(all && typeof all === 'object' ? all : {})) if (v?.failed_sha) out[k] = v.failed_sha
  return out
}

// marvin#1094: GitHub CI's verdict on main's head commit, from its check-runs, scoped to the checks branch protection
// requires (`required`; empty = every check counts). --paginate with a per-run --jq prints one JSON object per line
// across all pages (a per-page array would print one array per page, which doesn't parse as one). Any failure (gh,
// network, malformed output) THROWS: the caller says "unreachable" and waits; it never guesses green.
export async function fetchMainCiStatus(exec, repo, headSha, { required = requiredCheckNames() } = {}) {
  if (!headSha) throw new Error("main's head commit is unknown")
  const { stdout } = await exec('gh', ['api', `repos/${repo}/commits/${headSha}/check-runs`, '--paginate', '--jq', '.check_runs[] | {name, status, conclusion, completed_at}'], { timeout: 30_000 })
  const runs = String(stdout || '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => JSON.parse(l))
  const want = new Set(Array.isArray(required) ? required : [])
  const rollup = runs
    .filter((r) => r && typeof r === 'object' && (!want.size || want.has(r.name)))
    .map((r) => ({ __typename: 'CheckRun', name: r.name, status: String(r.status || '').toUpperCase(), conclusion: String(r.conclusion || '').toUpperCase(), completedAt: r.completed_at || null }))
  return ciState(rollup)
}

// Fetch the main CI workflow run for a given head SHA. Returns {id, run_attempt, conclusion, run_started_at, html_url} or throws.
export async function fetchMainRun(exec, repo, headSha) {
  if (!headSha) throw new Error("head commit is unknown")
  const { stdout } = await exec('gh', ['api', `repos/${repo}/actions/runs`, '-f', `head_sha=${headSha}`, '--jq', '.workflow_runs[] | select(.name == "CI") | {id, run_attempt, conclusion, run_started_at, html_url}'], { timeout: 30_000 })
  const runs = String(stdout || '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => JSON.parse(l))
  if (runs.length === 0) throw new Error(`No CI workflow run found for ${headSha}`)
  return runs[0]  // most recent first
}

// Fetch jobs from a specific workflow run attempt. Returns array of job objects with {name, conclusion, status, html_url}.
// Filters to the hardcoded main-red job list (must stay in sync with ci.yml's main-red job needs: list).
export async function fetchRunJobs(exec, repo, runId, attempt) {
  const MAIN_RED_JOBS = ["Rules", "Python tests", "Dashboard unit tests"]  // from ci.yml main-red needs
  const { stdout } = await exec('gh', ['api', `repos/${repo}/actions/runs/${runId}/attempts/${attempt}/jobs`, '--jq', '.jobs[] | {name, conclusion, status, html_url}'], { timeout: 30_000 })
  const jobs = String(stdout || '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => JSON.parse(l))
  return jobs.filter((j) => MAIN_RED_JOBS.includes(j.name))
}

// Attempt-based rerun detection and dispatch: check if main's CI run needs a rerun, and if so, dispatch one.
// Returns {rerunning: bool, resolved: null|'flaky'|'red'}.
export async function maybeRerunMain(exec, repo, headSha, { python = VENV_PYTHON, script = path.join(ROOT, 'lib', 'main_red.py'), log = () => {} } = {}) {
  if (!headSha || repo !== engineRepo()) return { rerunning: false }
  try {
    const run = await fetchMainRun(exec, repo, headSha)
    const attempt = Number(run.run_attempt || 1)

    // Attempt 1 failing → dispatch a rerun
    if (attempt === 1) {
      const jobs = await fetchRunJobs(exec, repo, run.id, attempt)
      const failed = jobs.filter((j) => j.conclusion === 'FAILURE').map((j) => j.name)
      if (failed.length > 0) {
        try {
          await exec('gh', ['run', 'rerun', String(run.id), '--failed', '--repo', repo], { timeout: 30_000 })
          log(`[merge-queue] dispatched rerun for ${repo}@${headSha}: ${failed.join(', ')}`)
        } catch (e) {
          log(`[merge-queue] could not dispatch rerun: ${String(e?.message || e).slice(0, 200)}`)
        }
        return { rerunning: true }
      }
    }

    // Attempt ≥ 2: check if still pending
    if (attempt >= 2 && !run.conclusion) {
      const startedAt = new Date(run.run_started_at || 0).getTime()
      const now = Date.now()
      const elapsed = now - startedAt
      if (elapsed > MAIN_CI_SILENT_MS) {
        log(`[merge-queue] rerun deadline passed for ${repo}@${headSha}`)
        return { rerunning: false }
      }
      return { rerunning: true }
    }

    // Attempt ≥ 2 and concluded
    if (attempt >= 2 && run.conclusion) {
      const jobs = await fetchRunJobs(exec, repo, run.id, attempt)
      const failed = jobs.filter((j) => j.conclusion === 'FAILURE').map((j) => j.name)

      if (failed.length === 0) {
        const attempt1Url = run.html_url.replace(/\/runs\/\d+/, `/runs/${run.id}/attempts/1`)
        const attempt2Url = run.html_url
        try {
          await exec(python, [script, 'flaky-resolved', '--sha', headSha, '--repo', repo,
                              '--first-run', attempt1Url, '--second-run', attempt2Url,
                              '--failed', ''],
                     { timeout: 90_000 })
          log(`[merge-queue] resolved as flaky for ${repo}@${headSha}`)
        } catch (e) {
          log(`[merge-queue] could not finalize flaky resolution: ${String(e?.message || e).slice(0, 200)}`)
        }
        return { rerunning: false, resolved: 'flaky' }
      } else {
        return { rerunning: false, resolved: 'red' }
      }
    }
  } catch (e) {
    log(`[merge-queue] could not check rerun status: ${String(e?.message || e).slice(0, 200)}`)
  }
  return { rerunning: false }
}

// owner_decisions.py rows that are MARVIN's move: the owner answered, nothing replied, and no work commit came after.
export function unbuiltFrom(rows) {
  return (Array.isArray(rows) ? rows : []).filter((r) => r && r.url && !r.addressed_by && !r.built_since).map((r) => r.url)
}

// The answered-but-unbuilt PRs, refreshed when asked (a trigger), one refresh at a time; a refresh asked for while one
// runs is run once more after it. GitHub unreadable: the last answer is kept (never "nothing unbuilt" on a failure).
export function createUnbuiltCache({ exec, python = VENV_PYTHON, script = OWNER_DECISIONS, log = () => {} }) {
  let urls = new Set()
  let at = null
  let inflight = null
  let dirty = false
  async function once() {
    try {
      const { stdout } = await exec(python, [script, 'waiting', '--json'], { timeout: 90_000 })
      urls = new Set(unbuiltFrom(JSON.parse(String(stdout || '[]'))))
      at = Date.now()
    } catch (e) {
      log(`[merge-queue] could not read owner decisions: ${String(e?.message || e).slice(0, 200)}`)
    }
  }
  function refresh() {
    if (inflight) { dirty = true; return inflight }
    inflight = (async () => {
      do { dirty = false; await once() } while (dirty)
    })().finally(() => { inflight = null })
    return inflight
  }
  return { refresh, get: () => urls, at: () => at, ready: () => at !== null }
}

// The open tickets that say main is red, or fix it (main-red, incident, bug+p0 "Main red"), for every repo of these
// owners, by repo: what MR Review needs for "main is red" on a Mac whose boards aren't loaded. Two search calls per
// refresh (a trigger), single flight; a failed read keeps the last answer.
const FIX_QUERIES = (owners) => {
  const who = owners.map((o) => `user:${o}`).join(' ')
  return [`is:issue is:open ${who} label:main-red,incident`, `is:issue is:open ${who} label:bug label:priority:p0 in:title "main red"`]
}
export function ticketsByRepo(searchResults) {
  const out = {}
  for (const item of searchResults || []) {
    const repo = String(item?.repository_url || '').match(/repos\/([^/]+\/[^/]+)$/)?.[1]
    if (!repo || !Number.isFinite(item.number)) continue
    const list = (out[repo] ||= [])
    if (!list.some((i) => i.number === item.number)) list.push({ number: item.number, title: item.title || '', state: 'OPEN', labels: (item.labels || []).map((l) => l?.name).filter(Boolean) })
  }
  return out
}
export function createFixTicketsCache({ exec, owners = () => [owner()], log = () => {} }) {
  let byRepo = {}
  let inflight = null
  let dirty = false
  async function once() {
    try {
      const results = []
      for (const q of FIX_QUERIES(owners())) {
        const { stdout } = await exec('gh', ['api', '-X', 'GET', 'search/issues', '-f', `q=${q}`, '-f', 'per_page=100'], { timeout: 30_000 })
        results.push(...(JSON.parse(String(stdout || '{}')).items || []))
      }
      byRepo = ticketsByRepo(results)
    } catch (e) {
      log(`[merge-queue] could not read main-red tickets: ${String(e?.message || e).slice(0, 200)}`)
    }
  }
  function refresh() {
    if (inflight) { dirty = true; return inflight }
    inflight = (async () => { do { dirty = false; await once() } while (dirty) })().finally(() => { inflight = null })
    return inflight
  }
  return { refresh, get: () => byRepo }
}

// The base branch of a repo: marvin's is main; another project's comes from its profile (asked once).
export function createBaseLookup({ exec, python = VENV_PYTHON, script = PROFILE_SCRIPT }) {
  const known = new Map([[engineRepo(), 'main']])
  return async (repo) => {
    if (known.has(repo)) return known.get(repo)
    let base = 'main'
    try { base = JSON.parse((await exec(python, [script, 'gate-info', repo], { timeout: 30_000 })).stdout).base_branch || 'main' } catch { /* main */ }
    known.set(repo, base)
    return base
  }
}

const PR_FIELDS = 'number,title,url,body,baseRefName,headRefName,headRefOid,mergeable,statusCheckRollup,isDraft,isCrossRepository'

// load(repo) for the queue runner: { openPrs (enriched), mainState }. Throws when GitHub can't be read: the runner
// then decides nothing (a queue never merges on a guess).
export function createQueueLoader({ exec, unbuilt, baseOf, health = readMainHealth, repairs = readRepairFailures, rebase = readRebaseStatus, covers = () => gateCheckNames(), required = () => requiredCheckNames() }) {
  return async (repo) => {
    const base = await baseOf(repo)
    // main's current commit, so an old local health check can't hold the queue (healthCountsFor). Unreadable: the
    // local check is ignored and CI's main-red ticket alone says red.
    let headSha = null
    let mainCi = null
    let ciSince = null
    let rerunning = false
    if (repo === engineRepo()) {
      // One read gives the head and its commit date (the silent-CI clock, marvin#1094). Either read failing: GitHub is
      // unreachable, and the queue waits with that reason instead of merging on an unknown main.
      try {
        const [sha, date] = String((await exec('gh', ['api', `repos/${repo}/commits/${base}`, '--jq', '.sha + " " + .commit.committer.date']))?.stdout || '').trim().split(/\s+/)
        headSha = sha || null
        ciSince = date || null
        mainCi = (await fetchMainCiStatus(exec, repo, headSha, { required: required() })).state

        // Check for reruns only if main is not already passing
        if (mainCi !== 'passing') {
          const rerunStatus = await maybeRerunMain(exec, repo, headSha)
          rerunning = rerunStatus.rerunning || false
        }
      } catch {
        mainCi = 'unreachable'
      }
    }

    const [prsOut, issuesOut] = await Promise.all([
      exec('gh', ['pr', 'list', '--repo', repo, '--state', 'open', '--limit', '100', '--json', PR_FIELDS]),
      exec('gh', ['issue', 'list', '--repo', repo, '--state', 'open', '--limit', '500', '--json', 'number,title,labels'])
    ])
    const prs = JSON.parse(String(prsOut?.stdout || ''))
    const issues = JSON.parse(String(issuesOut?.stdout || ''))
    if (!Array.isArray(prs) || !Array.isArray(issues)) throw new Error('GitHub did not answer with lists')

    return {
      openPrs: enrichForOrder(prs.filter((p) => !p.isCrossRepository).map((p) => ({ ...p, repo })), { repo, issues, unbuilt: unbuilt(), repairFailed: repairs(), rebaseStatus: rebase(), gateCovers: repo === engineRepo() ? covers() : null }),
      mainState: mainStateFrom({ issues, health: repo === engineRepo() ? health() : null, base, headSha, mainCi, ciSince, rerunning })
    }
  }
}

// The owner's Approve of a PR whose answers aren't built yet asks for the work now, not after the scan's grace hours
// (lib/owner_decisions.py `request`: files the one follow-up ticket, or says it is already filed). Once per PR per run.
export function createFollowUpRequester({ exec, python = VENV_PYTHON, script = OWNER_DECISIONS, log = () => {} }) {
  const asked = new Set()
  return (repo, number) => {
    const key = `${repo}#${number}`
    if (asked.has(key)) return Promise.resolve(false)
    asked.add(key)
    return exec(python, [script, 'request', '--repo', repo, '--pr', String(number)], { timeout: 90_000 })
      .then(({ stdout }) => { log(`[merge-queue] ${key}: answers not built yet; follow-up: ${String(stdout || '').trim().slice(0, 200)}`); return true })
      .catch((e) => { asked.delete(key); log(`[merge-queue] ${key}: could not request the follow-up: ${String(e?.message || e).slice(0, 200)}`); return false })
  }
}
