// The Workshop ▸ Now feed (#862): reads the sources next_step.js needs once, on a trigger, never on a timer. A source
// that fails (GitHub unreachable, a store error) keeps its last known value, and the result says as of when, so the
// view never turns an outage into an empty "nothing waiting". Pure apart from the injected api and storage.
import { buildNow } from './next_step.js'
import { readSaved, writeSaved } from './saved_state.js'
import { plainCause } from './pr_fetch_status.js'

export const SAVED_KEY = 'workshop.now'
// Trigger topics that change what the Now view shows (electron/main/index.js triggerHub, refresh server pings).
export const NOW_TOPICS = new Set(['activity', 'agents', 'board', 'mr', 'proposals', 'queue'])
// In-motion rows read their ticket's stage events; bounded so a flood of claims can't fan out into hundreds of reads.
const MAX_TIMELINES = 40

const EMPTY = { prs: [], tickets: [], projects: [], running: [], queue: [], proposals: [], machines: {}, prStatus: null, parity: null, amReport: null }

// marvin#1466: a list read across repos answers what it could and names the repos it couldn't ([{ repo, message }]).
// Those repos keep their last good rows (unless this read still carried some for them, from the main process's memory).
function keepFailedRepos(rows, prevRows, errors) {
  const bad = new Set(errors.map((e) => e?.repo).filter(Boolean))
  if (!bad.size) return rows
  const carried = new Set(rows.filter((r) => bad.has(r?.repo)).map((r) => r.repo))
  return [...rows, ...(Array.isArray(prevRows) ? prevRows : []).filter((r) => bad.has(r?.repo) && !carried.has(r.repo))]
}

// One read of every source. Returns { value, failed: [names], causes: [plain causes] }; value keeps `prev` for each
// failed source, and for each repo a source couldn't read.
export async function readSources(api, prev = EMPTY) {
  const value = { ...EMPTY, ...prev }
  const failed = []
  const errorsSeen = []
  const [prs, open, queue, proposals, parity, amReport] = await Promise.allSettled([
    api.mr.list(),
    api.activity.openTickets(),
    api.queue.list(),
    api.proposals?.list ? api.proposals.list() : Promise.resolve({ ok: true, proposals: [] }),
    api.mr.parity ? api.mr.parity() : Promise.resolve(null),
    api.mr.autoMergeReport ? api.mr.autoMergeReport() : Promise.resolve(null)
  ])
  if (prs.status === 'fulfilled' && Array.isArray(prs.value)) {
    // mr.list() never rejects for a repo GitHub turned away: it says so in mr.listStatus() (marvin#422).
    let status = null
    try { status = api.mr.listStatus ? await api.mr.listStatus() : null } catch { status = null }
    const errors = Array.isArray(status?.errors) ? status.errors : []
    value.prs = keepFailedRepos(prs.value, prev?.prs, errors)
    value.prStatus = status
    if (errors.length) { failed.push('pull requests'); errorsSeen.push(...errors) }
  } else {
    failed.push('pull requests')
    errorsSeen.push({ message: prs.reason?.message || prs.reason })
    value.prStatus = { errors: [{ message: prs.reason?.message || prs.reason }] }
  }
  if (open.status === 'fulfilled' && Array.isArray(open.value?.tickets)) {
    const errors = Array.isArray(open.value.failed) ? open.value.failed : []
    value.tickets = keepFailedRepos(open.value.tickets, prev?.tickets, errors)
    if (errors.length) { failed.push('tickets'); errorsSeen.push(...errors) }
    value.projects = Array.isArray(open.value.projects) ? open.value.projects : value.projects
    value.machines = open.value.machines && typeof open.value.machines === 'object' && !Array.isArray(open.value.machines) ? open.value.machines : value.machines
  } else {
    failed.push('tickets')
    errorsSeen.push({ message: open.reason?.message || open.reason })
  }
  if (queue.status === 'fulfilled' && queue.value && !queue.value.error) {
    value.running = queue.value.running || []
    value.queue = queue.value.queue || []
  } else failed.push('the ticket queue')
  if (proposals.status === 'fulfilled' && proposals.value?.ok !== false && Array.isArray(proposals.value?.proposals)) value.proposals = proposals.value.proposals
  else failed.push('proposals')
  if (parity.status === 'fulfilled') value.parity = parity.value ?? null
  else value.parity = null
  if (amReport.status === 'fulfilled') value.amReport = amReport.value ?? null
  else value.amReport = null
  const causes = [...new Set(errorsSeen.filter((e) => e?.message).map((e) => plainCause(String(e.message))))]
  return { value, failed, causes }
}

// The stage events of every item MARVIN has in hand (in motion or stuck), keyed "repo#number".
export async function readEvents(api, value, now = Date.now()) {
  const first = buildNow({ ...value, events: new Map() }, now)
  const keys = []
  for (const item of [...first.sections.marvin, ...first.sections.stuck]) {
    const repo = item.repo
    const n = item.type === 'pr' ? item.ticketNumber : item.number
    if (repo && n != null) keys.push([repo, n])
  }
  const events = new Map()
  await Promise.all(keys.slice(0, MAX_TIMELINES).map(([repo, n]) =>
    api.activity.timeline(n, repo).then((ev) => Array.isArray(ev) && events.set(`${repo}#${n}`, ev)).catch(() => {})))
  return events
}

// The heavy parts of a PR card the Now view never reads: left out of the saved copy so it fits in storage.
const UNSAVED_PR_FIELDS = ['rawBody', 'images', 'evidence', 'summary']
const UNSAVED_TOP_FIELDS = ['prStatus', 'parity', 'amReport']
const slimPr = (pr) => Object.fromEntries(Object.entries(pr || {}).filter(([k]) => !UNSAVED_PR_FIELDS.includes(k)))

export function loadSaved(storage) {
  const saved = readSaved(storage, SAVED_KEY)
  if (!saved || typeof saved.value !== 'object' || !saved.value) return null
  const { events = [], ...value } = saved.value
  let map
  try { map = new Map(Array.isArray(events) ? events : []) } catch { map = new Map() }
  const clean = Object.fromEntries(Object.entries(EMPTY).map(([k, d]) => [k, Array.isArray(d) ? (Array.isArray(value[k]) ? value[k] : d) : (value[k] && typeof value[k] === 'object' && !Array.isArray(value[k]) ? value[k] : d)]))
  return { value: clean, events: map, at: saved.at }
}

export function save(storage, value, events = new Map(), now = Date.now()) {
  const slimmed = { ...value, prs: (value.prs || []).map(slimPr) }
  for (const field of UNSAVED_TOP_FIELDS) delete slimmed[field]
  writeSaved(storage, SAVED_KEY, { ...slimmed, events: [...events] }, now)
}

// Per viewer; storage may be missing or throwing. (Was collapse state, PR #1030; pages replaced it in #1766.)
export const SECTION_STATE_KEY = 'workshop.now.sections'
// Each section's saved state (#1766): the page it's on and the key of that page's first row (its anchor), so Back
// and a refreshed list return to the same place. `collapsed` only applies to the waiting line now.
export function readSectionState(storage) {
  const v = readSaved(storage, SECTION_STATE_KEY)?.value
  if (!v || typeof v !== 'object' || Array.isArray(v)) return {}
  const out = {}
  for (const [k, s] of Object.entries(v)) {
    if (!s || typeof s !== 'object') continue
    const page = Number.isInteger(s.page) && s.page > 0 ? s.page : 0
    out[k] = { collapsed: s.collapsed === true, page, anchor: typeof s.anchor === 'string' ? s.anchor : null }
  }
  return out
}
export function writeSectionState(storage, state) {
  writeSaved(storage, SECTION_STATE_KEY, state)
}
// One change to the saved state: the waiting line flips `collapsed`; the pager sets `page` and `anchor`.
export function patchSectionState(state, id, patch) {
  return { ...state, [id]: { collapsed: false, page: 0, anchor: null, ...state?.[id], ...patch } }
}

// Search and filter support (#862, #1198): cache searchable blobs per item using WeakMap so repeated searches don't rebuild.
const blobCache = new WeakMap()
export function blobOf(item) {
  if (blobCache.has(item)) return blobCache.get(item)
  const parts = []
  if (item.number != null) parts.push(String(item.number))
  if (item.repo) {
    const short = item.repo.split('/').pop()
    parts.push(short)
    if (item.number != null) parts.push(`${short}#${item.number}`)
  }
  if (item.number != null) parts.push(`#${item.number}`)
  if (item.title) parts.push(item.title)
  if (item.project) parts.push(item.project)
  if (item.priority) parts.push(item.priority)
  if (item.type === 'pr' && item.ticketNumber != null) parts.push(`#${item.ticketNumber}`)
  if (Array.isArray(item.labels)) parts.push(...item.labels)
  if (item.type === 'proposal') parts.push('proposal')
  const blob = parts.join(' ').toLowerCase()
  blobCache.set(item, blob)
  return blob
}

// Search for items by query across the blob.
export function searchWorkshop(query, items) {
  if (!query || !query.trim()) return items
  const q = query.trim().toLowerCase()
  return items.filter((item) => blobOf(item).includes(q))
}

// Filter sections by query; null when no query so normal behavior is preserved.
export function filterSections(sections, query) {
  if (!query || !query.trim()) return null
  const filtered = {}
  for (const [sectionId, items] of Object.entries(sections)) {
    filtered[sectionId] = searchWorkshop(query, items)
  }
  return filtered
}

// Manage the last-looked timestamp for the "New since you last looked" group.
export const LAST_LOOKED_KEY = 'workshop.now.lastLooked'
export function readLastLooked(storage) {
  const saved = readSaved(storage, LAST_LOOKED_KEY)
  return saved?.value?.at ?? null
}
export function writeLastLooked(storage, now = Date.now()) {
  writeSaved(storage, LAST_LOOKED_KEY, { at: now }, now)
}

// Items whose `since` is after `lastLooked`, returned newest-first. Null/missing lastLooked yields [].
export function newSinceLastLooked(items, lastLooked) {
  if (!lastLooked || !Number.isFinite(lastLooked)) return []
  const newer = items.filter((i) => i.since != null && i.since > lastLooked)
  return newer.sort((a, b) => (b.since ?? 0) - (a.since ?? 0))
}

// One visit's view of lastLooked (#1202): `seen` is the previous visit's time, read once when the view mounts;
// markLooked(now) records this visit for the next one without changing `seen` (review finding, PR #1593).
export function lastLookedSession(storage) {
  const seen = readLastLooked(storage)
  let marked = false
  return {
    seen,
    markLooked(now = Date.now()) {
      if (marked) return
      marked = true
      writeLastLooked(storage, now)
    }
  }
}
