// MR Review across projects. The list spans every registered board repo; the
// merge gate (webhook-server/merge.js) is built in for marvin and profile-driven for other projects:
// they get Approve/Deny only when their profile opts in (merge_from_dashboard).
import { ciState } from '../../webhook-server/ci_status.js'
import { checksDigest, statusesDigest } from '../../webhook-server/gh_watch.js'

export const MARVIN_REPO = 'G-Eskayo/marvin'
export const NEEDS_REENGAGEMENT = 'needs-reengagement'

export const prKey = (repo, number) => `${repo}#${number}`
// marvin always (its gate is built in); another project only when its profile opted in (profiles.js).
export const canMergeFromDashboard = (repo, mergeable = new Set()) => repo === MARVIN_REPO || mergeable.has(repo)

// Seen-tracking used to store bare PR numbers (marvin only). Keep reading them, as marvin's.
export const normalizeSeen = (seen) => seen.map((x) => (typeof x === 'number' ? prKey(MARVIN_REPO, x) : x))

// listedAt(repo): when that repo's list was last read from GitHub (ms), for MR Review's "Last checked" (marvin#555).
export async function listOpenPrsAcrossRepos(repos, ghList, { listedAt = null } = {}) {
  const all = [MARVIN_REPO, ...repos.filter((r) => r !== MARVIN_REPO)]
  const prs = []
  const errors = []
  const readAt = (repo) => {
    try {
      const at = listedAt?.(repo)
      return Number.isFinite(at) ? at : null
    } catch {
      return null
    }
  }
  // Fetch all repos concurrently, but maintain original order and per-repo error isolation
  const results = await Promise.allSettled(all.map((repo) =>
    ghList(repo).then((list) => ({ repo, list, at: readAt(repo) }))
  ))

  // Process results in original order
  results.forEach((result, index) => {
    const repo = all[index]
    if (result.status === 'fulfilled') {
      for (const pr of result.value.list) prs.push({ ...pr, repo, listedAt: result.value.at })
    } else {
      // One project's outage must not hide every other project's MRs.
      errors.push({ repo, message: String(result.reason?.message || result.reason) })
    }
  })

  return { prs, errors }
}

// Derive the repo from the PR url itself rather than trusting a flag the renderer sends.
export function repoFromPrUrl(url) {
  const m = typeof url === 'string' ? url.match(/^https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/pull\/\d+/) : null
  return m ? m[1] : null
}

// What `gh pr list` is asked for. GraphQL cost grows with every nested field, and `files` is the expensive
// one, so the status dot (polled every minute; it only counts PRs) gets the light form -- the full form
// (bodies for the evidence schema, files and branch names for merge order, labels and draft for grouping by project,
// marvin#848) is for the list itself. Merged PRs for the shared state need only number,body,headRefName (ticket_evidence).
export function prListArgs(repo, { light = false, state = 'open' } = {}) {
  const fields = light ? 'number,title,url' : 'number,title,url,isDraft,body,files,baseRefName,headRefName,headRefOid,mergeable,statusCheckRollup,labels,createdAt'
  return ['pr', 'list', '--repo', repo, '--state', state, '--limit', '200', '--json', fields]
}

// What a merged PR's body is read for: ticket_evidence._claims (lib/ticket_evidence.py), a work verb then #N. Keeping
// only those phrases leaves its answer the same for every ticket and cuts the merged list ~40x (marvin's 200 merged
// PRs: 634 KB with bodies, 16 KB with claims; 2026-12-14), so the whole feed stays far under the copy cap.
const WORK_CLAIM = /\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?|references|implements|addresses)\b\s*:?\s*#\d+/gi

export function workClaims(body) {
  return (String(body || '').match(WORK_CLAIM) || []).join('\n')
}

export function slimMergedPr(p) {
  return { number: p.number, headRefName: p.headRefName || '', body: workClaims(p.body) }
}

export function mergedPrListArgs(repo) {
  return ['pr', 'list', '--repo', repo, '--state', 'merged', '--limit', '200', '--json', 'number,body,headRefName']
}

// The commits whose checks are still running, from a repo's cached PR list: what the check watch (gh_watch.js,
// marvin#555) asks GitHub about every ~20 s with an ETag. One entry per commit, carrying what the list showed, so only a
// real difference re-reads the list. A light list (no rollup, no head commit) has nothing to watch.
export function pendingCheckHeads(repo, prs) {
  if (!Array.isArray(prs)) return []
  const heads = new Map()
  for (const p of prs) {
    if (!p || !p.headRefOid || !Array.isArray(p.statusCheckRollup) || heads.has(p.headRefOid)) continue
    if (ciState(p.statusCheckRollup).state !== 'pending') continue
    const has = (t) => p.statusCheckRollup.some((c) => c && c.__typename === t)
    heads.set(p.headRefOid, {
      repo,
      sha: p.headRefOid,
      checkRuns: has('CheckRun') ? checksDigest(p.statusCheckRollup) : null,
      statuses: has('StatusContext') ? statusesDigest(p.statusCheckRollup) : null
    })
  }
  return [...heads.values()]
}
