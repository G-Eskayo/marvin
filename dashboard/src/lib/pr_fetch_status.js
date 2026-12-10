// MR Review's Open list must never look like "nothing to review" when GitHub couldn't be reached (marvin#422).
// On 2026-10-14 every gh call failed for ~9 minutes and the list showed 0; there were 13 open PRs.
const CAUSES = [
  // The gh gate (bin/gh) turning a call away while it cools down, and githubState waiting out that cooldown.
  [/API rate limit:.*deferred, cooldown until|cooling down/i, 'GitHub paused'],
  [/error connecting|could not resolve|no such host|ENOTFOUND|ECONNREFUSED|ETIMEDOUT|network/i, 'no network, or GitHub unreachable'],
  [/rate limit|secondary rate|HTTP 403/i, 'GitHub rate limit'],
  [/auth|HTTP 401|credentials/i, 'GitHub sign-in expired']
]
export const plainCause = (msg) => (CAUSES.find(([re]) => re.test(msg || '')) || [null, String(msg || 'unknown error').split('\n')[0].slice(0, 120)])[1]

// "10:11" today, "Dec 1 10:11" before today: when the list shown was true (local time, 24 h).
export function clock(ms, now = Date.now()) {
  const d = new Date(ms)
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  return d.toDateString() === new Date(now).toDateString() ? hm : `${d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })} ${hm}`
}

function ago(ms) {
  const m = Math.round(Math.max(0, ms) / 60_000)
  return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`
}

// marvin#1466: the laptop reads the Mini's feed; when that was stale or unreachable the list was read from GitHub
// directly -- a current read, said as such, with how old the Mini's copy was (its own data time, not this Mac's).
function peerFallback(source, now) {
  if (source.state === 'missing' || !Number.isFinite(source.dataAt)) return "The Mini isn't answering, so this list was read from GitHub directly."
  return `The Mini last read GitHub ${ago(now - source.dataAt)}, so this list was read from GitHub directly.`
}

// marvin#1463: the primary host reads its own github-feed.json; when stale or unreadable, falls back to a direct gh read.
function localFallback(source, now) {
  if (source.state === 'missing' || !Number.isFinite(source.dataAt)) return 'The local feed is unavailable, so this list was read from GitHub directly.'
  return `The feed last updated ${ago(now - source.dataAt)}, so this list was read from GitHub directly.`
}

// marvin#954: on a pull-only node (mac-mini-2012) the list is read from the Mini's feed, not GitHub. `source` says how old
// it is: a quiet line while fresh, amber when the Mini stopped answering, red when there is nothing from it at all.
// Never "sign in": that machine holds no GitHub credential by design.
function miniBanner(source, errors) {
  if (source.state === 'fresh' && !errors.length) return { tone: 'info', text: source.text }
  if (source.state === 'fresh') {
    const names = errors.map((e) => String(e.repo).split('/').pop()).join(', ')
    return { tone: 'amber', text: `${source.text} Not in the Mini's feed yet: ${names}.` }
  }
  return { tone: source.state === 'missing' ? 'red' : 'amber', text: source.text }
}

export function prFetchBanner({ errors = [], projects = 0, lastGoodAt = null, source = null } = {}, now = Date.now()) {
  if (source?.from === 'mini') return miniBanner(source, errors)
  if (source?.from === 'local') {
    if (!errors.length) {
      if (source.state === 'fresh') return null
      return { tone: 'info', text: localFallback(source, now) }
    }
    // All local states with errors: errors always name their cause and repos
    const causes = [...new Set(errors.map((e) => plainCause(e.message)))].join('; ')
    const all = projects > 0 && errors.length >= projects
    if (all && !lastGoodAt) return { tone: 'red', text: `Can't reach GitHub yet (${causes}), and no list is saved from an earlier read; it will load once GitHub answers.` }
    if (all) return { tone: 'red', text: `Couldn't reach GitHub for all ${projects} projects (${causes}), showing data from ${clock(lastGoodAt, now)}.` }
    const names = errors.map((e) => String(e.repo).split('/').pop()).join(', ')
    return { tone: 'amber', text: `Couldn't read ${errors.length} project${errors.length === 1 ? '' : 's'} (${names}: ${causes}). Their PRs may be missing or out of date.` }
  }
  if (!errors.length) return source?.from === 'peer' && source.via === 'direct' ? { tone: 'info', text: peerFallback(source, now) } : null
  // Errors always name their cause and, unless every project failed, their repos -- on the feed path too.
  const causes = [...new Set(errors.map((e) => plainCause(e.message)))].join('; ')
  const all = projects > 0 && errors.length >= projects
  if (all && !lastGoodAt) return { tone: 'red', text: `Can't reach GitHub yet (${causes}), and no list is saved from an earlier read; it will load once GitHub answers.` }
  if (all) return { tone: 'red', text: `Couldn't reach GitHub for all ${projects} projects (${causes}), showing data from ${clock(lastGoodAt, now)}.` }
  const names = errors.map((e) => String(e.repo).split('/').pop()).join(', ')
  return { tone: 'amber', text: `Couldn't read ${errors.length} project${errors.length === 1 ? '' : 's'} (${names}: ${causes}). Their PRs may be missing or out of date.` }
}

export function reviewDotStatus({ status, fetch } = {}, now = Date.now()) {
  const banner = fetch ? prFetchBanner(fetch, now) : null
  if (!banner || banner.tone === 'info') return { dot: status, note: null }
  if (banner.tone === 'red') return { dot: 'grey', note: fetch?.source?.from === 'mini' ? banner.text : "Couldn't reach GitHub" }
  return { dot: status, note: banner.text }
}
