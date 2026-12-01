// The Workshop ▸ Now feed (#862): reads the sources next_step.js needs once, on a trigger, never on a timer. A source
// that fails (GitHub unreachable, a store error) keeps its last known value, and the result says as of when, so the
// view never turns an outage into an empty "nothing waiting". Pure apart from the injected api and storage.
import { buildNow } from './next_step.js'
import { readSaved, writeSaved } from './saved_state.js'

export const SAVED_KEY = 'workshop.now'
// Trigger topics that change what the Now view shows (electron/main/index.js triggerHub, refresh server pings).
export const NOW_TOPICS = new Set(['activity', 'agents', 'board', 'mr', 'proposals', 'queue'])
// In-motion rows read their ticket's stage events; bounded so a flood of claims can't fan out into hundreds of reads.
const MAX_TIMELINES = 40

const EMPTY = { prs: [], tickets: [], projects: [], running: [], queue: [], proposals: [], machines: {} }

// One read of every source. Returns { value, failed: [names] }; value keeps `prev` for each failed source.
export async function readSources(api, prev = EMPTY) {
  const value = { ...EMPTY, ...prev }
  const failed = []
  const [prs, open, queue, proposals] = await Promise.allSettled([
    api.mr.list(),
    api.activity.openTickets(),
    api.queue.list(),
    api.proposals?.list ? api.proposals.list() : Promise.resolve({ ok: true, proposals: [] })
  ])
  if (prs.status === 'fulfilled' && Array.isArray(prs.value)) value.prs = prs.value
  else failed.push('pull requests')
  if (open.status === 'fulfilled' && Array.isArray(open.value?.tickets)) {
    value.tickets = open.value.tickets
    value.projects = Array.isArray(open.value.projects) ? open.value.projects : value.projects
    value.machines = open.value.machines && typeof open.value.machines === 'object' && !Array.isArray(open.value.machines) ? open.value.machines : value.machines
  } else failed.push('tickets')
  if (queue.status === 'fulfilled' && queue.value && !queue.value.error) {
    value.running = queue.value.running || []
    value.queue = queue.value.queue || []
  } else failed.push('the ticket queue')
  if (proposals.status === 'fulfilled' && proposals.value?.ok !== false && Array.isArray(proposals.value?.proposals)) value.proposals = proposals.value.proposals
  else failed.push('proposals')
  return { value, failed }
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
const slimPr = (pr) => Object.fromEntries(Object.entries(pr || {}).filter(([k]) => !UNSAVED_PR_FIELDS.includes(k)))

export function loadSaved(storage) {
  const saved = readSaved(storage, SAVED_KEY)
  if (!saved || typeof saved.value !== 'object' || !saved.value) return null
  const { events = [], ownerSince = {}, ...value } = saved.value
  let map
  try { map = new Map(Array.isArray(events) ? events : []) } catch { map = new Map() }
  const clean = Object.fromEntries(Object.entries(EMPTY).map(([k, d]) => [k, Array.isArray(d) ? (Array.isArray(value[k]) ? value[k] : d) : (value[k] && typeof value[k] === 'object' && !Array.isArray(value[k]) ? value[k] : d)]))
  return { value: clean, events: map, at: saved.at, ownerSince: (ownerSince && typeof ownerSince === 'object' && !Array.isArray(ownerSince)) ? ownerSince : {} }
}

export function save(storage, value, events = new Map(), now = Date.now(), ownerSince = {}) {
  writeSaved(storage, SAVED_KEY, { ...value, prs: (value.prs || []).map(slimPr), events: [...events], ownerSince }, now)
}

// Each section's open/closed state and whether it shows every row, per viewer (owner, PR #1030: "for long lists make
// them collapsable so not to overwhelm the length of the page"). Storage may be missing or throwing.
export const SECTION_STATE_KEY = 'workshop.now.sections'
export const SEEN_KEY = 'workshop.now.seen'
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

// Read and write the timestamp of when the user last looked at the Workshop (for "new since" group).
// Returns the timestamp (ms) or null if not set.
export function readSeenState(storage) {
  const v = readSaved(storage, SEEN_KEY)?.value
  if (typeof v === 'number' && v > 0) return v
  return null
}
export function writeSeenState(storage, now) {
  writeSaved(storage, SEEN_KEY, now)
}
// The rows a section shows: all of them when asked, else the first SHOWN_ROWS.
export function shownRows(list, all) {
  return all || list.length <= SHOWN_ROWS ? list : list.slice(0, SHOWN_ROWS)
}
// One click's change to the saved state: the header flips `collapsed`, "Show all"/"Show fewer" flips `all`.
export function patchSectionState(state, id, patch) {
  return { ...state, [id]: { collapsed: false, all: false, ...state?.[id], ...patch } }
}

// Track when each item became the owner's move (moved to yours/marvin/next/stuck section). Returns updated state.
// First call with an initial state: once per session, before visibility tracking starts. After that, call on every
// feed update to remember which items are newly "your move" (or newly in marvin, etc).
// Prunes entries for items no longer in the feed to prevent unbounded storage growth.
export function trackOwnerSince(seenState, items, now) {
  const state = { ...seenState }
  // Record timestamps for items in owner-move sections.
  for (const item of items) {
    const section = item.step?.section
    if (section && section !== 'waiting') {
      const key = `${item.key}:${section}`
      if (!state[key]) state[key] = now
    }
  }
  // Prune entries for items no longer present. Build a set of all current item keys across all sections.
  const currentKeys = new Set()
  for (const item of items) {
    if (item.step?.section && item.step.section !== 'waiting') {
      currentKeys.add(`${item.key}:${item.step.section}`)
    }
  }
  // Remove entries for sections that no longer contain the item (e.g., item left that section).
  for (const key of Object.keys(state)) {
    if (!currentKeys.has(key)) {
      delete state[key]
    }
  }
  return state
}

// Items that became owner's move since `lastLookedAt`. Checks section history: if an item is now in a "move" section
// (yours, marvin, next, stuck) and its ownerSince timestamp is after lastLookedAt, it's new.
export function newSince(items, lastLookedAt, ownerSince = {}) {
  if (!lastLookedAt) return []
  return items.filter((item) => {
    const section = item.step?.section
    if (section === 'waiting') return false
    const key = `${item.key}:${section}`
    const since = ownerSince[key]
    return since && since > lastLookedAt
  })
}
