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

// Each section's open/closed state and whether it shows every row, per viewer (owner, PR #1030: "for long lists make
// them collapsable so not to overwhelm the length of the page"). Storage may be missing or throwing.
export const SECTION_STATE_KEY = 'workshop.now.sections'
export const SHOWN_ROWS = 10
export function readSectionState(storage) {
  const v = readSaved(storage, SECTION_STATE_KEY)?.value
  if (!v || typeof v !== 'object' || Array.isArray(v)) return {}
  const out = {}
  for (const [k, s] of Object.entries(v)) if (s && typeof s === 'object') out[k] = { collapsed: s.collapsed === true, all: s.all === true }
  return out
}
export function writeSectionState(storage, state) {
  writeSaved(storage, SECTION_STATE_KEY, state)
}
// The rows a section shows: all of them when asked, else the first SHOWN_ROWS.
export function shownRows(list, all) {
  return all || list.length <= SHOWN_ROWS ? list : list.slice(0, SHOWN_ROWS)
}
// One click's change to the saved state: the header flips `collapsed`, "Show all"/"Show fewer" flips `all`.
export function patchSectionState(state, id, patch) {
  return { ...state, [id]: { collapsed: false, all: false, ...state?.[id], ...patch } }
}
