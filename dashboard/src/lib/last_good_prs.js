// marvin#1466: MR Review never goes blank because a GitHub read failed. The main process keeps each repo's last good
// list in memory, but an app restart while GitHub is paused (and the Mini's feed unreachable) starts with none. So the
// screen saves each repo's last good open PRs (saved state first, marvin#236) and, for a repo the read named as failed
// with nothing in its place, shows the saved rows read-only: they may have merged since, so no Approve on them.
import { readSaved, writeSaved } from './saved_state.js'

export const SAVED_PRS_KEY = 'mr.open.lastGood'
export const SAVED_CARD = 'Saved from an earlier read while GitHub is unreachable: Approve and Deny come back when it answers.'
// Heavy parts of a card left out of the saved copy so it fits in storage (same cut as the Workshop's saved copy).
const UNSAVED = ['rawBody', 'images', 'evidence', 'summary']
const slim = (pr) => Object.fromEntries(Object.entries(pr || {}).filter(([k]) => !UNSAVED.includes(k)))

// list: the PRs just read; status: mr.listStatus() ({ errors: [{ repo }] }). Returns the list to show.
export function withLastGood(list, status, storage, now = Date.now()) {
  const rows = Array.isArray(list) ? list : []
  const saved = readSaved(storage, SAVED_PRS_KEY)?.value
  const byRepo = saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {}
  const bad = new Set((Array.isArray(status?.errors) ? status.errors : []).map((e) => e?.repo).filter(Boolean))
  const groups = new Map()
  for (const p of rows) if (p?.repo && !p.fromSaved) groups.set(p.repo, [...(groups.get(p.repo) || []), p])
  // Repos read fine now: their saved copy becomes this read (none listed = none open).
  const next = {}
  for (const repo of new Set([...Object.keys(byRepo), ...groups.keys()])) {
    if (bad.has(repo)) next[repo] = byRepo[repo]
    else next[repo] = { at: now, prs: (groups.get(repo) || []).map(slim) }
  }
  writeSaved(storage, SAVED_PRS_KEY, next, now)
  const filled = []
  for (const repo of bad) {
    if (groups.has(repo)) continue // the main process still had this repo's last good rows
    const keep = Array.isArray(byRepo[repo]?.prs) ? byRepo[repo].prs : []
    for (const p of keep) if (p && typeof p === 'object') filled.push({ ...p, repo, fromSaved: true, savedAt: byRepo[repo].at ?? null, canMerge: false, readOnlyReason: SAVED_CARD })
  }
  return filled.length ? [...rows, ...filled] : rows
}
