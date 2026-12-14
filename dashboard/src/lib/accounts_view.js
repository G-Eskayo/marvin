// Vitals > Accounts (marvin#974; card design awaiting Gil's approval in #640): the rows from lib/accounts.py, as the
// card shows them. Pure, O(rows).

import { STALE_AFTER_MS } from './staleness.js'

// state -> the Health palette's severity (HealthDashboard.jsx SEVERITY_COLOR) and the words on the row.
export const STATE_VIEW = {
  failed: { severity: 'red', word: 'Needs renewing' },
  expiring: { severity: 'yellow', word: 'Runs out soon' },
  unreachable: { severity: 'unmonitored', word: "Couldn't check" },
  works: { severity: 'green', word: 'Works' },
  not_set_up: { severity: 'unmonitored', word: 'Not set up' },
  not_needed: { severity: 'unmonitored', word: 'Not needed here' }
}
const ORDER = ['failed', 'expiring', 'unreachable', 'works', 'not_set_up', 'not_needed']

export function isStale(verifiedAt, now = Date.now()) {
  if (!verifiedAt) return true
  const verifiedMs = new Date(verifiedAt).getTime()
  if (!Number.isFinite(verifiedMs)) return true
  return now - verifiedMs > STALE_AFTER_MS
}

export function daysLeft(expiresAt, now = Date.now()) {
  const t = Date.parse(expiresAt || '')
  return Number.isFinite(t) ? Math.floor((t - now) / 86_400_000) : null
}

export function effectiveState(row, now = Date.now()) {
  if (!row || typeof row.state !== 'string') return 'unreachable'
  if (row.state !== 'works') return row.state
  if (row.live === false || isStale(row.verified_at, now)) return 'unreachable'
  return 'works'
}

export function demoteReason(row, now = Date.now()) {
  if (row?.state !== 'works' || effectiveState(row, now) === 'works') return ''
  if (row.live === false) return ''
  if (isStale(row.verified_at, now)) {
    const ago = formatAgo(row.verified_at, now)
    return ago === 'never' ? 'never confirmed' : `last confirmed ${ago} ago`
  }
  return ''
}

function formatAgo(verifiedAt, now = Date.now()) {
  if (!verifiedAt) return 'never'
  const ms = now - new Date(verifiedAt).getTime()
  if (!Number.isFinite(ms) || ms < 0) return 'never'
  const mins = Math.round(ms / 60_000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins} min`
  const hours = Math.round(mins / 60)
  if (hours < 24) return `${hours} h`
  return `${Math.round(hours / 24)} d`
}

export function expiryText(row, now = Date.now()) {
  const d = daysLeft(row?.expires_at, now)
  if (d == null) return row?.state === 'works' ? 'no expiry date' : ''
  const date = String(row.expires_at).slice(0, 10)
  const about = row.estimated ? 'about ' : ''
  if (d < 0) return `expired ${about}${date}`
  return `${d === 0 ? 'today' : `${d} day${d === 1 ? '' : 's'}`} left (${about}${date})`
}

// The card: machines in a fixed order (this one first), rows worst-first; "not needed" rows folded into a count.
export function accountsSummary(rows = [], { thisMachine = null, now = Date.now() } = {}) {
  const machines = new Map()
  for (const r of Array.isArray(rows) ? rows : []) {
    if (!r || typeof r.id !== 'string') continue
    const m = r.machine || 'unknown'
    if (!machines.has(m)) machines.set(m, [])
    machines.get(m).push(r)
  }
  const groups = [...machines.entries()].map(([machine, list]) => {
    const shown = list.filter((r) => r.state !== 'not_needed').sort((a, b) => ORDER.indexOf(effectiveState(a, now)) - ORDER.indexOf(effectiveState(b, now)))
    return { machine, rows: shown, hidden: list.length - shown.length, worst: effectiveState(shown[0], now) || 'unreachable' }
  })
  groups.sort((a, b) => (a.machine === thisMachine ? -1 : b.machine === thisMachine ? 1 : ORDER.indexOf(a.worst) - ORDER.indexOf(b.worst) || a.machine.localeCompare(b.machine)))
  const all = groups.flatMap((g) => g.rows)
  const countByEffective = (s) => all.filter((r) => effectiveState(r, now) === s).length
  const worst = all.map((r) => effectiveState(r, now)).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))[0] || 'unreachable'
  const failedCount = countByEffective('failed')
  const expiringCount = countByEffective('expiring')
  const hasWorking = all.some((r) => effectiveState(r, now) === 'works' || effectiveState(r, now) === 'expiring')
  // PR 1575 review: "All signed in" only when nothing shown is unchecked; otherwise say how many couldn't be checked.
  const uncheckedCount = countByEffective('unreachable')
  const headline = failedCount
    ? `${failedCount} need${failedCount === 1 ? 's' : ''} renewing`
    : expiringCount ? `${expiringCount} run${expiringCount === 1 ? 's' : ''} out soon`
    : !hasWorking ? 'Nothing verified yet'
    : uncheckedCount ? `${uncheckedCount} couldn't be checked` : 'All signed in'
  return { groups, worst, severity: STATE_VIEW[worst]?.severity || 'unmonitored', headline }
}
