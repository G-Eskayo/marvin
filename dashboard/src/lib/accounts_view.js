// Vitals > Accounts (marvin#974; card design awaiting Gil's approval in #640): the rows from lib/accounts.py, as the
// card shows them. Pure, O(rows).

// state -> the Health palette's severity (HealthDashboard.jsx SEVERITY_COLOR) and the words on the row.
export const STATE_VIEW = {
  failed: { severity: 'red', word: 'Needs renewing' },
  expiring: { severity: 'yellow', word: 'Runs out soon' },
  unreachable: { severity: 'unmonitored', word: "Couldn't check" },
  configured: { severity: 'unmonitored', word: 'Configured (not verified live)' },
  works: { severity: 'green', word: 'Works' },
  not_set_up: { severity: 'unmonitored', word: 'Not set up' },
  not_needed: { severity: 'unmonitored', word: 'Not needed here' }
}
const ORDER = ['failed', 'expiring', 'unreachable', 'configured', 'works', 'not_set_up', 'not_needed']
const UNVERIFIED = new Set(['unreachable', 'configured'])

export function daysLeft(expiresAt, now = Date.now()) {
  const t = Date.parse(expiresAt || '')
  return Number.isFinite(t) ? Math.floor((t - now) / 86_400_000) : null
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
export function accountsSummary(rows = [], { thisMachine = null, generatedAt = Date.now(), staleAfterMs = 2 * 15 * 60 * 1000 } = {}) {
  const machines = new Map()
  for (const r of Array.isArray(rows) ? rows : []) {
    if (!r || typeof r.id !== 'string') continue
    const m = r.machine || 'unknown'
    if (!machines.has(m)) machines.set(m, [])
    machines.get(m).push(r)
  }
  const groups = [...machines.entries()].map(([machine, list]) => {
    const shown = list.filter((r) => r.state !== 'not_needed').sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state))
    return { machine, rows: shown, hidden: list.length - shown.length, worst: shown[0]?.state || 'works' }
  })
  groups.sort((a, b) => (a.machine === thisMachine ? -1 : b.machine === thisMachine ? 1 : ORDER.indexOf(a.worst) - ORDER.indexOf(b.worst) || a.machine.localeCompare(b.machine)))
  const all = groups.flatMap((g) => g.rows)
  const live = all.filter((r) => r.state !== 'not_set_up' && r.state !== 'not_needed')
  const verified = live.filter((r) => !UNVERIFIED.has(r.state))  // only rows that were actually checked
  const count = (s) => all.filter((r) => r.state === s).length
  // For severity, use worst among verified rows (not unverified ones like unreachable/configured)
  const worst = verified.length > 0
    ? verified.map((r) => r.state).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))[0]
    : live.length > 0
      ? live.map((r) => r.state).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))[0]
      : null

  // Staleness check: per-group (per machine), not global. One fresh machine must not hide a stale one.
  // Design: unparsable checked_at means stale (can't verify freshness). Skip if no timestamps found (mock data).
  let isStale = false
  let stalenessHours = 0
  let hasAnyTimestamps = false
  for (const group of groups) {
    if (group.rows.length === 0) continue
    const times = group.rows.map((r) => Date.parse(r.checked_at || '')).filter((t) => Number.isFinite(t))
    if (times.length > 0) {
      hasAnyTimestamps = true
      const newestInGroup = Math.max(...times)
      if (generatedAt - newestInGroup > staleAfterMs) {
        isStale = true
        stalenessHours = Math.ceil((generatedAt - newestInGroup) / (60 * 60 * 1000))
        break
      }
    } else if (group.rows.length > 0 && hasAnyTimestamps) {
      // If any other group has timestamps but this one doesn't, this group is stale
      isStale = true
      break
    }
  }

  // Build headline
  let headline = ''
  let forcedSeverity = null
  if (count('failed')) {
    headline = `${count('failed')} need${count('failed') === 1 ? 's' : ''} renewing`
  } else if (count('expiring')) {
    headline = `${count('expiring')} run${count('expiring') === 1 ? 's' : ''} out soon`
  } else if (all.length === 0 || live.length === 0) {
    // No rows at all, or rows exist but all are not_set_up/not_needed
    headline = 'Nothing checked yet'
    forcedSeverity = 'unmonitored'
  } else if (live.every((r) => UNVERIFIED.has(r.state))) {
    // All monitored rows are unverified (unreachable or configured)
    headline = "Couldn't verify any accounts"
    forcedSeverity = 'unmonitored'
  } else if (isStale) {
    // Some rows verified but data is stale (per-group check caught it)
    headline = stalenessHours > 0
      ? `Last checked ${stalenessHours}h ago — may be stale`
      : 'Accounts data is stale'
    forcedSeverity = 'unmonitored'
  } else {
    headline = 'All signed in'
  }

  const severity = forcedSeverity || STATE_VIEW[worst]?.severity || 'unmonitored'
  return { groups, worst, severity, headline }
}
