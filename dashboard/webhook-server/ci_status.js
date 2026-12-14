import { readFileSync } from 'fs'
import os from 'os'
import path from 'path'
import { MergeFailure, refusal } from './failure.js'

const FAILED = new Set(['FAILURE', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE'])
export const CI_CHECKS_TIMEOUT_MS = 70 * 60_000
const UNSET_TIME = '0001-01-01T00:00:00Z'

function isStartedAt(t) {
  return t != null && String(t) !== UNSET_TIME && String(t).trim() !== ''
}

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
      const finished = c.status === 'COMPLETED' || (!!c.conclusion && !!c.completedAt)
      if (!finished) pending.push(name)
      // Cancelled before any runner picked it up (marvin#1021): it never ran, so it is waiting, never green.
      else if (c.conclusion === 'CANCELLED' && !isStartedAt(c.startedAt)) pending.push(name)
      else if (c.conclusion === 'CANCELLED') failing.push(name)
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
  const finished = st === 'COMPLETED' || (!!c.conclusion && !!c.completedAt)
  const startedAt = isStartedAt(c.startedAt) ? c.startedAt : null
  const completedAt = isStartedAt(c.completedAt) ? c.completedAt : null
  let status
  let done = finished
  if (finished && concl === 'CANCELLED' && !startedAt) {
    status = 'not-started'
    done = false
  } else if (finished && concl === 'CANCELLED') {
    status = 'failed'
  } else {
    status = finished ? (FAILED.has(concl) ? 'failed' : RUN_STATE[concl] || 'neutral') : st === 'IN_PROGRESS' ? 'running' : 'queued'
  }
  return { key: `run|${c.workflowName || ''}|${c.name}`, name: c.name || 'check', status, done, startedAt, completedAt }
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

// After the gate passes, waits for all required checks on the pushed commit to pass on GitHub (marvin#1094).
// names: list of check names from requiredCheckNames(). If empty, returns immediately (nothing to wait for).
// sha: the commit sha that was pushed (HEAD right before the push).
// preSha: the origin HEAD before the rebase (used to detect if the PR head was force-pushed by someone else).
// sleep: optional function (ms) => Promise; defaults to setTimeout.
// timeoutMs: how long to wait; defaults to CI_CHECKS_TIMEOUT_MS (70 min).
// pollMs: how often to check; defaults to 10 seconds.
// now: optional function () => number; defaults to Date.now.
// Throws MergeFailure with codes: CI_FAILED (action reengage), CI_TIMEOUT (action escalate), or HEAD_MOVED (action escalate).
export async function waitForRequiredChecks(prUrl, exec, names, { sha, preSha, sleep = null, timeoutMs = CI_CHECKS_TIMEOUT_MS, pollMs = 10_000, now = Date.now } = {}) {
  if (!Array.isArray(names) || !names.length) return
  if (!sha) {
    // Required checks but no pushed commit to wait on: never merge unverified (#1580; the gap #1094 closes).
    throw new MergeFailure(refusal('CI_UNVERIFIED', 'escalate',
      "the gate couldn't tell which commit it pushed, so GitHub's required checks can't be confirmed on it",
      'Nothing is wrong with the PR as far as anyone knows. Approve again; if it repeats, the merge server needs a look.'))
  }
  if (!/^[0-9a-f]{40}$/.test(sha)) throw new Error('invalid sha')

  const sleepFn = sleep || ((ms) => new Promise((r) => setTimeout(r, ms)))
  const startTime = now()
  const deadline = startTime + timeoutMs
  const requiredNames = new Set(names)
  let shaConfirmed = false  // Track when GitHub has registered our pushed commit

  while (now() < deadline) {
    let rollup, headRefOid
    try {
      const fields = ['statusCheckRollup', 'headRefOid']
      const { stdout } = await exec('gh', ['pr', 'view', prUrl, '--json', fields.join(',')])
      const parsed = JSON.parse(stdout)
      rollup = parsed.statusCheckRollup
      headRefOid = parsed.headRefOid
    } catch {
      await sleepFn(pollMs)
      continue
    }

    // Verify the pushed commit is registered on GitHub (headRefOid must match what we pushed)
    if (headRefOid !== sha) {
      // The old head (preSha) still showing: GitHub hasn't registered the push yet, keep waiting.
      // Any other head, or the old one after ours was seen: someone else pushed (HEAD_MOVED), at once, not after 70 min.
      const someoneElse = preSha ? headRefOid !== preSha : false
      if (shaConfirmed || someoneElse) {
        throw new MergeFailure(refusal('HEAD_MOVED', 'escalate',
          'the PR head was force-pushed by someone else while waiting for checks to pass',
          'This is a timing issue, not a problem with the PR. Approve again when ready.'))
      }
      await sleepFn(pollMs)
      continue
    }

    // GitHub has now registered our pushed commit
    shaConfirmed = true

    // Filter to only required checks, using per-name dedup (checkRuns)
    const runs = checkRuns(rollup)
    const required = runs.filter((r) => requiredNames.has(r.name))
    const missing = [...requiredNames].filter((n) => !runs.some((r) => r.name === n))

    // All required checks must be present and passing
    if (missing.length > 0) {
      await sleepFn(pollMs)
      continue
    }

    const failing = required.filter((r) => r.status === 'failed')
    const pending = required.filter((r) => !r.done)

    if (failing.length > 0) {
      throw new MergeFailure(refusal('CI_FAILED', 'reengage',
        `GitHub's checks failed on the merged commit: ${failing.map((r) => r.name).join(', ')}`,
        'Fix what the failing checks report. The PR was sent back for rework.', 'reengage'))
    }

    if (pending.length === 0) return

    // All required checks are present and pending: keep waiting
    await sleepFn(pollMs)
  }

  // Timed out
  throw new MergeFailure(refusal('CI_TIMEOUT', 'escalate',
    `GitHub's checks did not finish within ${Math.max(1, Math.round(timeoutMs / 60000))} min on the merged commit`,
    'Wait for them to finish, then verify the commit is green. The PR was not sent back.'))
}
