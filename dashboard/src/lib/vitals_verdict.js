import { formatAgo } from './check_progress.js'

// Build age information from a copy metadata object (from readHealthStatus/readHealthStatusFresh).
// Returns { stale, ago, old } where:
//   - stale: boolean, true when copy.stale is true
//   - ago: string or null, human-readable age (e.g. "20 s ago", "4 min ago")
//   - old: string or null, age description suitable for display (e.g. "20 min old", "2 h old")
export function verdictAge(copy) {
  if (!copy || typeof copy !== 'object') {
    return { stale: false, ago: null, old: null }
  }

  const stale = !!copy.stale
  const ageMs = copy.ageS != null ? copy.ageS * 1000 : null
  const ago = ageMs != null ? formatAgo(ageMs) : null

  let old = null
  if (ageMs != null) {
    const ageS = Math.floor(ageMs / 1000)
    if (ageS < 60) {
      old = `${ageS} s old`
    } else if (ageS < 3600) {
      old = `${Math.floor(ageS / 60)} min old`
    } else {
      old = `${Math.floor(ageS / 3600)} h old`
    }
  }

  return { stale, ago, old }
}

// The verdict to colour (marvin#899 review): a stale copy can't vouch for "healthy", so stale green, stale grey (no
// status file: the sweep never ran or its output is gone) and no verdict at all show amber. Stale red and yellow
// keep their own severity.
export function shownOverall(overall, copy) {
  const { stale } = verdictAge(copy)
  if (!stale) return overall
  return overall === 'red' || overall === 'yellow' ? overall : 'yellow'
}
