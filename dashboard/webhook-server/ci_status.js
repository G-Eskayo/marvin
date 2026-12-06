import { readFileSync } from 'fs'
import os from 'os'
import path from 'path'
import { MergeFailure, refusal } from './failure.js'

const FAILED = new Set(['FAILURE', 'TIMED_OUT', 'CANCELLED', 'ACTION_REQUIRED', 'STARTUP_FAILURE'])

export const CI_WAIT_TIMEOUT_MS = 65 * 60_000
export const CI_WAIT_INTERVAL_MS = 30_000

// What GitHub says about a PR's checks (`gh pr view --json statusCheckRollup`): none / passing / pending / failing.
// Handles both kinds of entry: Actions check runs and the older commit statuses.
// ignore (marvin#1099): names of checks the merge gate runs itself (gateChecks). GitHub's copy of those doesn't count:
// the gate runs them again on the commit it merges, so a cancelled or failed GitHub run of one never holds a PR.
export function ciState(rollup, { ignore = null } = {}) {
  const failing = []
  const pending = []
  const skip = new Set(Array.isArray(ignore) ? ignore : [])
  const counted = (rollup || []).filter((c) => !skip.has(c?.__typename === 'StatusContext' ? c.context : c?.name))
  for (const c of counted) {
    if (c.__typename === 'StatusContext') {
      const name = c.context || 'status'
      if (c.state === 'FAILURE' || c.state === 'ERROR') failing.push(name)
      else if (c.state === 'PENDING' || c.state === 'EXPECTED') pending.push(name)
    } else {
      const name = c.name || 'check'
      if (c.status !== 'COMPLETED') pending.push(name)
      else if (FAILED.has(c.conclusion)) failing.push(name)
    }
  }
  const state = !counted.length ? 'none' : failing.length ? 'failing' : pending.length ? 'pending' : 'passing'
  return { state, failing, pending }
}

// One row per check, for MR Review's progress bar and drill-down (marvin#555): its name, a plain state
// (passed / failed / skipped / neutral / running / queued), whether it finished, and GitHub's own start and finish
// times (strings, untouched; a commit status has only when it was posted, and no finish time). ciState above is what
// the merge gate decides on and is unchanged by this.
const RUN_STATE = { SUCCESS: 'passed', SKIPPED: 'skipped', NEUTRAL: 'neutral', STALE: 'neutral' }
function checkRow(c) {
  if (c.__typename === 'StatusContext') {
    const s = String(c.state || '').toUpperCase()
    const status = s === 'SUCCESS' ? 'passed' : s === 'FAILURE' || s === 'ERROR' ? 'failed' : s === 'PENDING' ? 'running' : 'queued'
    return { key: `status|${c.context}`, name: c.context || 'status', status, done: status === 'passed' || status === 'failed', startedAt: c.startedAt || c.createdAt || null, completedAt: null }
  }
  const st = String(c.status || '').toUpperCase()
  const concl = String(c.conclusion || '').toUpperCase()
  const done = st === 'COMPLETED'
  const status = done ? (FAILED.has(concl) ? 'failed' : RUN_STATE[concl] || 'neutral') : st === 'IN_PROGRESS' ? 'running' : 'queued'
  return { key: `run|${c.workflowName || ''}|${c.name}`, name: c.name || 'check', status, done, startedAt: c.startedAt || null, completedAt: c.completedAt || null }
}

// A re-run leaves the old run beside the new one: the newer wins. Newer = later start; a run not started yet (no start
// time) that is still pending is newer than a finished one.
function newer(a, b) {
  const ta = Date.parse(a.startedAt)
  const tb = Date.parse(b.startedAt)
  if (Number.isFinite(ta) && Number.isFinite(tb)) return tb >= ta ? b : a
  if (a.done !== b.done) return a.done ? b : a
  return b
}

export function checkRuns(rollup) {
  if (!Array.isArray(rollup)) return []
  const byKey = new Map()
  for (const c of rollup) {
    if (!c || typeof c !== 'object') continue
    const row = checkRow(c)
    byKey.set(row.key, byKey.has(row.key) ? newer(byKey.get(row.key), row) : row)
  }
  return [...byKey.values()].map(({ key, ...row }) => row)
}

// marvin#1094: state of the checks that branch protection requires. Returns the rollup's state
// restricted to `names` only: each required name that is absent from the rollup, or is failed,
// or is still running, is named. A name that never appears reads as pending (waiting for it).
// Cancelled checks are treated as pending (inconclusive, not a real failure).
export function requiredChecksState(rollup, names) {
  if (!Array.isArray(names) || !names.length) return { state: 'none', failing: [], pending: [] }

  const byKey = new Map()
  for (const c of (rollup || [])) {
    if (!c || typeof c !== 'object') continue
    const row = checkRow(c)
    const prev = byKey.get(row.key)
    const selected = prev ? newer(prev.row, row) : row
    const selectedOrig = selected === row ? c : prev.origEntry
    byKey.set(row.key, { row: selected, origEntry: selectedOrig })
  }

  const byName = new Map()
  for (const { row, origEntry } of byKey.values()) {
    const isCancelled = origEntry?.__typename === 'CheckRun' && String(origEntry?.conclusion || '').toUpperCase() === 'CANCELLED'
    byName.set(row.name, { ...row, _cancelled: isCancelled })
  }

  const failing = []
  const pending = []
  for (const name of names) {
    const row = byName.get(name)
    if (!row) pending.push(name)
    else if (row.status === 'failed' && !row._cancelled) failing.push(name)
    else if (!row.done || row.status === 'neutral' || row.status === 'skipped' || row._cancelled) pending.push(name)
  }
  const state = !names.length ? 'none' : failing.length ? 'failing' : pending.length ? 'pending' : 'passing'
  return { state, failing, pending }
}

// Merging waits for the repo's own CI when it has one. Failing checks mean the code is wrong, so the PR goes back
// for rework with the check names; running checks are only a reason to wait (the PR is not sent back). A repo
// with no CI is unaffected, and a metadata hiccup does not block (the merge gate still retests locally).
// ignore: the checks the gate itself runs (marvin#1099); only GitHub-only checks (the secret scan) are waited for.
export async function assertChecksGreen(prUrl, exec, { ignore = null } = {}) {
  let rollup
  try {
    const { stdout } = await exec('gh', ['pr', 'view', prUrl, '--json', 'statusCheckRollup'])
    rollup = JSON.parse(stdout).statusCheckRollup
  } catch {
    return
  }
  const { state, failing, pending } = ciState(rollup, { ignore })
  if (state === 'failing') {
    throw new MergeFailure(refusal('CI_FAILED', 'request', `GitHub's checks failed on this PR: ${failing.join(', ')}`,
      'Fix what the failing checks report. The PR is sent back for rework.', 'reengage'))
  }
  if (state === 'pending') {
    throw new MergeFailure(refusal('CI_PENDING', 'request', `GitHub's checks are still running: ${pending.join(', ')}`,
      'Wait for them to finish, then approve again. The PR was not sent back.'))
  }
}

// marvin#1099: the names of the checks the merge gate runs itself, from a checkout's .github/required-checks.json
// (the gate's own list: every check not marked CI-only). GitHub's copy of these never holds a PR. Unreadable or broken:
// [] (nothing is ignored; the gate itself refuses a broken list when it runs).
export function gateCheckNames(dir = path.join(os.homedir(), '.agents')) {
  try {
    const checks = JSON.parse(readFileSync(path.join(dir, '.github', 'required-checks.json'), 'utf8')).checks
    return Array.isArray(checks) ? checks.filter((c) => c && (c.where || 'both') === 'both' && typeof c.name === 'string').map((c) => c.name) : []
  } catch {
    return []
  }
}

// marvin#1094: every check name branch protection requires on main (.github/required-checks.json, CI-only ones
// included: the secret scan). Main's own CI is judged on these alone, so an optional check can't make main red.
// Unreadable or broken: [] (the caller then counts every check: never fewer than branch protection).
export function requiredCheckNames(dir = path.join(os.homedir(), '.agents')) {
  try {
    const checks = JSON.parse(readFileSync(path.join(dir, '.github', 'required-checks.json'), 'utf8')).checks
    return Array.isArray(checks) ? checks.filter((c) => c && typeof c.name === 'string').map((c) => c.name) : []
  } catch {
    return []
  }
}

// marvin#1094: wait for all required checks to report their outcome on a pushed SHA. The push to origin may take
// seconds for GitHub to see, so a first poll reporting the pre-push head (a stale view) is tolerated: keep polling.
// But if a later poll reports a *third* different SHA (a newer push between the gate's push and now), that is
// HEAD_MOVED: the merge must wait behind the newer push's gate. Never throws for GitHub errors (rate limit, etc.):
// keeps polling and lets the caller see CI_TIMEOUT if the checks never report.
export async function waitForRequiredChecks(prUrl, exec, { sha, names, sleep = (ms) => new Promise((r) => setTimeout(r, ms)), now = Date.now, timeoutMs = CI_WAIT_TIMEOUT_MS, intervalMs = CI_WAIT_INTERVAL_MS } = {}) {
  if (!sha || !Array.isArray(names) || !names.length) return
  const start = now()
  let seenTargetSha = false
  while (true) {
    try {
      const { stdout } = await exec('gh', ['pr', 'view', prUrl, '--json', 'headRefOid,statusCheckRollup'])
      const { headRefOid, statusCheckRollup } = JSON.parse(stdout)
      const headSha = String(headRefOid || '').trim()
      if (headSha && headSha !== sha) {
        if (seenTargetSha) {
          throw new MergeFailure(refusal('HEAD_MOVED', 'gate', 'this PR received a newer push while the gate was waiting for the previous push\'s checks',
            'Approve again when the newer push\'s gate finishes. The PR was not sent back for rework.'))
        }
      } else if (headSha === sha) {
        seenTargetSha = true
        const { state, failing, pending } = requiredChecksState(statusCheckRollup, names)
        if (state === 'failing') {
          throw new MergeFailure(refusal('CI_FAILED', 'gate', `checks on this PR failed after the gate rebased: ${failing.join(', ')}`,
            'Fix what the failing checks report. The PR is sent back for rework.', 'reengage'))
        }
        if (state === 'passing') return
      }
    } catch (e) {
      if (e instanceof MergeFailure) throw e
    }
    if (now() - start > timeoutMs) {
      try {
        const { stdout } = await exec('gh', ['pr', 'view', prUrl, '--json', 'headRefOid,statusCheckRollup'])
        const { headRefOid, statusCheckRollup } = JSON.parse(stdout)
        const headSha = String(headRefOid || '').trim()
        const { pending: stillPending } = requiredChecksState(statusCheckRollup, names)

        // Check if the head moved to a different SHA (a newer push landed)
        if (headSha && headSha !== sha) {
          throw new MergeFailure(refusal('HEAD_MOVED', 'gate', 'this PR received a newer push while the gate was waiting for the previous push\'s checks',
            'Approve again when the newer push\'s gate finishes. The PR was not sent back for rework.'))
        }

        // Head is either the target SHA or unknown: throw CI_TIMEOUT unconditionally
        throw new MergeFailure(refusal('CI_TIMEOUT', 'gate', `checks on this PR did not finish within ${Math.max(1, Math.round(timeoutMs / 60000))} min${stillPending.length ? `: ${stillPending.join(', ')}` : ''}`,
          'Wait for them to finish, then approve again. The PR was not sent back.'))
      } catch (e) {
        if (e instanceof MergeFailure) throw e
        throw new MergeFailure(refusal('CI_TIMEOUT', 'gate', `checks on this PR did not finish within ${Math.max(1, Math.round(timeoutMs / 60000))} min`,
          'Wait for them to finish, then approve again. The PR was not sent back.'))
      }
    }
    await sleep(intervalMs)
  }
}

// After the gate's checks pass, say so on the commit it merges, so GitHub shows what was really checked. Best effort:
// a refused or failed post never blocks the merge.
export async function postGateStatus(prUrl, exec, names = []) {
  try {
    const m = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/pull\/\d+/.exec(String(prUrl))
    if (!m) return false
    const sha = String((await exec('gh', ['pr', 'view', prUrl, '--json', 'headRefOid', '--jq', '.headRefOid']))?.stdout || '').trim()
    if (!/^[0-9a-f]{40}$/.test(sha)) return false
    const what = names.length ? names.join(', ') : 'the required checks'
    await exec('gh', ['api', `repos/${m[1]}/statuses/${sha}`, '-f', 'state=success', '-f', 'context=MARVIN gate',
      '-f', `description=${`Passed on the rebased commit: ${what}`.slice(0, 140)}`])
    return true
  } catch {
    return false
  }
}
