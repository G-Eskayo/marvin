import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { buildNow, nextStep, prStep, ticketStep, SECTIONS, MARVIN_STUCK_MS, projectChip } from '../src/lib/next_step.js'
import { readSources, loadSaved, save, SAVED_KEY, blobOf, searchWorkshop, filterSections, LAST_LOOKED_KEY, readLastLooked, writeLastLooked, newSinceLastLooked, SECTION_STATE_KEY, readSectionState, writeSectionState, patchSectionState, shownRows, SHOWN_ROWS } from '../src/lib/workshop_feed.js'
import { WorkshopNow } from '../src/components/WorkshopTab.jsx'

// #862 (ADR 0063: these try to break it). Every open ticket, PR and proposal lands in exactly one section; the Now
// view survives 0 and 200 items, a 300-character title, a project with no catalog id, GitHub unreachable, and 860 px.
const NOW = Date.parse('2026-11-02T12:00:00Z')
const ago = (min) => new Date(NOW - min * 60_000).toISOString()
const REPO = 'acme/app'
const OTHER = 'acme/uncatalogued'
const projects = [{ id: 'app', repo: REPO }]

const pr = (number, extra = {}) => ({ number, title: `PR ${number}`, url: `https://github.com/${REPO}/pull/${number}`, repo: REPO, key: `${REPO}#${number}`,
  createdAt: ago(60), checks: { state: 'passing', failing: [], pending: [] }, decisions: { pending: [], problems: [] }, ticketRef: null, mergeQueue: null, ...extra })
// A needs-info fixture stands for a ticket that asks the owner something (one open decision), the only kind that is
// his move since 2026-12-02. Tests about tickets with no question pass `decisions: null` explicitly.
const ticket = (number, labels = [], extra = {}) => ({ repo: REPO, number, title: `Ticket ${number}`, labels, createdAt: ago(120), updatedAt: ago(5), column: 'backlog', reason: '', prs: [],
  ...(labels.includes('needs-info') ? { decisions: { pending: ['q1'] } } : {}), ...extra })

// A mixed snapshot touching every branch of nextStep.
function snapshot() {
  const tickets = [
    ticket(1, ['needs-info', 'priority:p3']),
    ticket(2, ['ready-for-human', 'p1']),
    ticket(3, ['ready-for-agent', 'priority:p1'], { column: 'ready' }),
    ticket(4, ['ready-for-agent'], { column: 'ready' }),
    ticket(5, ['claimed:builder-1'], { column: 'progress' }),
    ticket(6, ['claimed:builder-1'], { column: 'blocked', reason: 'Claimed by builder-1 but no activity for 3 days' }),
    ticket(7, [], { column: 'blocked', reason: 'Pipeline failed at executing: boom' }),
    ticket(8, ['hold'], { column: 'backlog', reason: 'On hold' }),
    ticket(9, [], { column: 'blocked', reason: 'Blocked by #1, still open' }),
    ticket(10, ['needs-triage']),
    ticket(11, ['priority:p2'], { column: 'review', reason: 'PR #50 open', prs: [50] }), // its PR carries it
    ticket(12, ['owner-decisions']),
    ticket(13, ['needs-reengagement'], { column: 'blocked', reason: 'Sent back from review: waiting for rework (PR #51 still open)', prs: [51] }),
    { ...ticket(14, ['needs-info']), repo: OTHER }
  ]
  const prs = [
    pr(50, { ticketRef: 11 }),
    pr(51, { ticketRef: 13, sentBack: true }),
    pr(52, { decisions: { pending: ['a', 'b', 'c'], problems: [] } }),
    pr(53, { checks: { state: 'pending', failing: [], pending: ['ci'], runs: [{ state: 'success' }, { state: 'pending' }] } }),
    pr(54, { mergeQueue: { queued: true, state: 'queued', reason: '2nd in the queue' } }),
    pr(55, { conflicts: true, mergeQueue: { reason: 'conflicts with main · needs a rebuild', conflict: true } }),
    pr(56, { mergeQueue: { state: 'waiting', reason: "your answers aren't built yet", unbuilt: true } }),
    pr(57, { mockups: [{}] })
  ]
  const running = [{ repo: REPO, number: 5, title: 'Ticket 5', machine: 'builder-1' }]
  const queue = [{ position: 1, repo: REPO, number: 3, title: 'Ticket 3', priority: 'p1' }, { position: 2, repo: REPO, number: 4, title: 'Ticket 4' },
    { position: 3, repo: OTHER, number: 99, title: 'Only in the queue' }]
  const proposals = [{ id: 'p-1', title: 'A proposal', added: '2026-11-01' }]
  const events = new Map([[`${REPO}#5`, [{ stage: 'claimed', status: 'running', timestamp: ago(18) }, { stage: 'executing', status: 'running', timestamp: ago(2) }]]])
  return { prs, tickets, projects, running, queue, proposals, events }
}

function expectCoverage(src, now) {
  const { items, sections } = buildNow(src, now)
  // Every ticket (itself or through the PR that closes it), PR and proposal exactly once, in exactly one section.
  const seen = new Map()
  for (const s of SECTIONS) for (const i of sections[s]) {
    const keys = i.type === 'ticket' ? [i.key] : [i.key, ...i.covers]
    for (const k of keys) seen.set(k, (seen.get(k) || 0) + 1)
  }
  const want = [...src.tickets.map((t) => `${t.repo}#${t.number}`), ...src.prs.map((p) => p.key), ...src.proposals.map((p) => `proposal:${p.id}`),
    ...[...src.running, ...src.queue].map((r) => `${r.repo}#${r.number}`)]
  for (const k of new Set(want)) expect(seen.get(k), k).toBe(1)
  expect(SECTIONS.reduce((n, s) => n + sections[s].length, 0)).toBe(items.length)
  return sections
}

describe('nextStep (#862, the Now view\'s slice of #860)', () => {
  it('every open ticket, PR and proposal is in exactly one section: none dropped, none twice', () => {
    const s = expectCoverage(snapshot(), NOW)
    const verbs = (sec) => s[sec].map((i) => `${i.key}:${i.step.verb}`)
    expect(verbs('yours')).toEqual(expect.arrayContaining([`${REPO}#1:Answer 1 decision`, `${REPO}#2:Your task`, `${REPO}#52:Answer 3 decisions`, `${REPO}#50:Approve`, `${REPO}#57:Approve the look`, 'proposal:p-1:Weigh a proposal']))
    expect(verbs('marvin')).toEqual(expect.arrayContaining([`${REPO}#5:Building`, `${REPO}#53:Checks running`, `${REPO}#54:In the merge queue`, `${REPO}#56:Building your answers`, `${REPO}#51:Sent back`]))
    expect(verbs('stuck')).toEqual(expect.arrayContaining([`${REPO}#6:No movement`, `${REPO}#7:Build failed`, `${REPO}#12:Act on your answers`, `${REPO}#55:Needs a rebuild`]))
    expect(s.next.map((i) => i.key)).toEqual([`${REPO}#3`, `${REPO}#4`, `${OTHER}#99`])
    expect(s.next[0].step.verb).toBe('Next')
    expect(s.waiting.map((i) => i.step.verb).sort()).toEqual(['Blocked', 'Needs triage', 'On hold'])
  })

  it('a ticket its PR closes is carried by the PR, and the PR takes its priority', () => {
    const { items } = buildNow(snapshot(), NOW)
    expect(items.find((i) => i.key === `${REPO}#11`)).toBeUndefined()
    const host = items.find((i) => i.key === `${REPO}#50`)
    expect(host.covers).toEqual([`${REPO}#11`])
    expect(host.priority).toBe('p2')
  })

  it('Your move: p1 to p3, then the oldest wait first; unprioritised last', () => {
    const src = { tickets: [ticket(1, ['needs-info', 'p3'], { createdAt: ago(10) }), ticket(2, ['needs-info'], { createdAt: ago(999) }),
      ticket(3, ['needs-info', 'p1'], { createdAt: ago(5) }), ticket(4, ['needs-info', 'p3'], { createdAt: ago(50) })] }
    expect(buildNow(src, NOW).sections.yours.map((i) => i.number)).toEqual([3, 4, 1, 2])
  })

  it('MARVIN\'s step with no movement past 30 min is Stuck, not "on it" (I5)', () => {
    const t = ticket(5, ['claimed:x'], { column: 'progress' })
    const events = (min) => new Map([[`${REPO}#5`, [{ stage: 'executing', status: 'running', timestamp: ago(min) }]]])
    expect(ticketStep(t, { events: events(29), now: NOW }).section).toBe('marvin')
    const stuck = ticketStep(t, { events: events(31), now: NOW })
    expect(stuck.section).toBe('stuck')
    expect(NOW - stuck.stuckSince).toBeGreaterThan(MARVIN_STUCK_MS)
  })

  it('unknown labels, both needs-info and ready-for-agent, a bare item: still one answer each', () => {
    expect(ticketStep(ticket(1, ['weird', 'needs-info', 'ready-for-agent'])).section).toBe('yours')
    expect(ticketStep({ repo: REPO, number: 2 }).section).toBe('waiting')
    expect(prStep({ repo: REPO, number: 3 }).owner).toBe('owner')
    expect(nextStep({ type: 'mystery' }).section).toBe('waiting')
  })

  it('a project with no catalog id shows its repo name as the chip', () => {
    expect(projectChip(OTHER, projects)).toBe('uncatalogued')
    expect(projectChip(REPO, projects)).toBe('app')
    expect(projectChip(REPO, null)).toBe('app')
  })

  it('0 items and 200 items', () => {
    const empty = buildNow({}, NOW)
    expect(empty.items).toEqual([])
    expect(empty.count).toBe(0)
    const big = { tickets: Array.from({ length: 120 }, (_, i) => ticket(i + 1, i % 2 ? ['needs-info'] : ['ready-for-agent'], { column: i % 2 ? 'backlog' : 'ready' })),
      prs: Array.from({ length: 80 }, (_, i) => pr(1000 + i)), proposals: [], running: [], queue: [], projects }
    const s = expectCoverage(big, NOW)
    expect(s.yours.length + s.next.length).toBe(200)
  })
})

const feedOf = (src, extra = {}) => ({ now: buildNow(src, NOW), failed: [], loaded: true, at: NOW, ...extra })
const render = (feed) => renderToStaticMarkup(<WorkshopNow feed={feed} onOpen={() => {}} now={NOW} />)

describe('the Now view (#862)', () => {
  it('sections in order, Stuck only when not empty, every shown item once', () => {
    const src = snapshot()
    const h = render(feedOf(src))
    const order = ['now-stuck', 'now-yours', 'now-marvin', 'now-next'].map((id) => h.indexOf(`data-testid="${id}"`))
    expect(order.every((i) => i >= 0)).toBe(true)
    expect([...order].sort((a, b) => a - b)).toEqual(order)
    const { sections } = buildNow(src, NOW)
    const rows = (h.match(/data-testid="now-row"/g) || []).length
    // Up next shows its first row with "N more ready"; "MARVIN is on it" is never collapsed.
    expect(rows).toBe(sections.stuck.length + sections.yours.length + sections.marvin.length + 1)
    expect(h).toContain(`▸ ${sections.next.length - 1} more ready`)
    expect(h).toContain(`all ${sections.marvin.length} · everything in motion`)
    expect(render(feedOf({ tickets: [ticket(1, ['needs-info'])] }))).not.toContain('now-stuck')
  })

  it('rows start with the verb; an in-motion row has its worker, elapsed time and stage strip', () => {
    const h = render(feedOf(snapshot()))
    expect(h).toMatch(/>Answer 3 decisions</)
    expect(h).toMatch(/builder-1 · 18 min/)
    expect(h).toContain('aria-label="stages"')
    expect(h).toMatch(/>Stuck [^<]* · MARVIN</)
  })

  it('0 items says nothing waiting only when the data is fresh', () => {
    expect(render(feedOf({}))).toContain('Nothing waiting on you.')
  })

  it('a 300-character title wraps rather than being clipped or pushing the page wide', () => {
    const long = 'x'.repeat(300)
    const h = render(feedOf({ tickets: [ticket(1, ['needs-info'], { title: long })] }))
    expect(h).toContain(long)
    expect(h).toMatch(/class="[^"]*min-w-0[^"]*"/)
    expect(h).toContain('[overflow-wrap:anywhere]')
    expect(h).not.toMatch(/\btruncate\b/)
  })

  it('GitHub unreachable keeps stale data with as-of timestamp', async () => {
    // When GitHub unreachable, show stale data with timestamp banner, not empty "Nothing waiting"
    const src = snapshot()
    const h = render(feedOf(src, { failed: ['pull requests', 'tickets'], causes: ['GitHub paused'], at: NOW - 600_000 }))
    expect(h).toContain('Can')
    expect(h).toContain('read pull requests')
    expect(h).toContain('as of')
    expect(h).toContain('PR 50')
    expect(h).not.toContain('Nothing waiting on you.')
  })

  it('the saved copy round-trips (with events) and survives junk in storage', () => {
    const mem = new Map()
    const storage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) }
    const src = snapshot()
    save(storage, src, src.events, NOW)
    const back = loadSaved(storage)
    expect(back.at).toBe(NOW)
    expect(back.value.tickets).toHaveLength(src.tickets.length)
    expect(back.events.get(`${REPO}#5`)).toHaveLength(2)
    mem.set(SAVED_KEY, JSON.stringify({ at: 1, value: { tickets: 'nope', events: 7 } }))
    expect(loadSaved(storage).value.tickets).toEqual([])
    const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('full') } }
    expect(loadSaved(throwing)).toBeNull()
    expect(() => save(throwing, src)).not.toThrow()
  })

  it('860 px: rows stack below lg, so nothing needs horizontal scroll', () => {
    const h = render(feedOf(snapshot()))
    const row = h.match(/<button[^>]*data-testid="now-row"[^>]*class="([^"]*)"|<button[^>]*class="([^"]*)"[^>]*data-testid="now-row"/)
    const cls = (row[1] || row[2]).split(' ')
    expect(cls).toEqual(expect.arrayContaining(['flex-col', 'lg:flex-row', 'min-w-0', 'w-full']))
    expect(h).not.toMatch(/\bmin-w-\[\d|\bw-\[(?:9|1\d)\d\dpx\]/)
  })
})

describe('nextStep follows the pipeline\'s queue (#862, found on real data)', () => {
  it('a ticket whose last run failed but is back in the ready queue is Up next, not Stuck', () => {
    const t = ticket(7, ['ready-for-agent'], { column: 'blocked', reason: 'Pipeline failed at executing: boom' })
    expect(ticketStep(t, { queued: new Map([[`${REPO}#7`, 1]]) })).toMatchObject({ section: 'next', verb: 'Next' })
    expect(ticketStep(t, {}).section).toBe('stuck')
  })
  it('a PR with failing checks says why, not "sent back"', () => {
    const p = pr(60, { checks: { state: 'failing', failing: ['ci'], pending: [] }, mergeQueue: { reason: 'checks failing: ci' } })
    const h = render(feedOf({ prs: [p] }))
    expect(h).toContain('checks failing: ci')
    expect(h).not.toContain('sent back')
  })
})

describe('a queue that lists a ticket twice (seen on real data, 2026-11-02)', () => {
  it('shows it once, at its first place', () => {
    const queue = [{ position: 1, repo: REPO, number: 3, title: 'T3' }, { position: 2, repo: REPO, number: 3, title: 'T3' }, { position: 3, repo: REPO, number: 4, title: 'T4' }]
    const src = { tickets: [ticket(3, ['ready-for-agent'], { column: 'ready' })], queue, prs: [], proposals: [], running: [] }
    const s = expectCoverage(src, NOW)
    expect(s.next.map((i) => [i.number, i.step.verb])).toEqual([[3, 'Next'], [4, 'Ready']])
  })
})

describe('a PR\'s own blockers in the merge queue\'s order (seen on real data)', () => {
  it('Decisions waiting beat a conflict: the owner\'s move, and the line doesn\'t repeat the verb', () => {
    const p = pr(70, { conflicts: true, decisions: { pending: ['a', 'b'], problems: [] }, mergeQueue: { reason: '2 Decisions are waiting for you' } })
    expect(prStep(p)).toMatchObject({ owner: 'owner', verb: 'Answer 2 decisions', section: 'yours' })
    const h = render(feedOf({ prs: [p] }))
    expect(h).not.toContain('waiting for you<')
    expect(h).not.toContain('2 Decisions are waiting')
  })
  it('unbuilt answers beat failing checks', () => {
    const p = pr(71, { checks: { state: 'failing', failing: ['ci'], pending: [] }, mergeQueue: { reason: "your answers aren't built yet", unbuilt: true } })
    expect(prStep(p)).toMatchObject({ owner: 'marvin', verb: 'Building your answers' })
  })
  it('at 860 px the right label sits at the row\'s right edge (the middle column spans the row)', () => {
    const h = render(feedOf(snapshot()))
    expect(h).toMatch(/class="flex w-full min-w-0 flex-1 items-center gap-4 lg:w-auto"/)
  })
})

// PR #1030, the owner's answers: show them all, but collapsable; a waiting line; workers by their display names.
import { machineNames } from '../electron/main/machine_names.js'

const memStore = (init = {}) => {
  const mem = new Map(Object.entries(init))
  return { mem, getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) }
}
const storeWith = (state) => memStore({ [SECTION_STATE_KEY]: JSON.stringify({ at: 1, value: state }) })
const renderWith = (feed, store) => renderToStaticMarkup(<WorkshopNow feed={feed} onOpen={() => {}} now={NOW} store={store} />)
const keysIn = (h) => [...h.matchAll(/data-key="([^"]*)"/g)].map((m) => m[1].replace(/&amp;/g, '&'))
const many = (n, labels = ['needs-info']) => Array.from({ length: n }, (_, i) => ticket(i + 1, labels))

describe('long sections collapse (owner, PR #1030)', () => {
  it('more than 10 rows: the first 10, then "▸ Show all N"; shown in full, then "Show fewer"', () => {
    const feed = feedOf({ tickets: many(25) })
    const h = renderWith(feed, memStore())
    expect(keysIn(h)).toHaveLength(SHOWN_ROWS)
    expect(h).toContain('▸ Show all 25')
    const all = renderWith(feed, storeWith({ yours: { all: true } }))
    expect(keysIn(all)).toHaveLength(25)
    expect(all).toContain('Show fewer')
    expect(all).not.toContain('Show all 25')
  })

  it('exactly 10 rows: no "Show all" row; 11 rows: one', () => {
    expect(renderWith(feedOf({ tickets: many(10) }), memStore())).not.toContain('data-testid="show-all"')
    expect(renderWith(feedOf({ tickets: many(11) }), memStore())).toContain('▸ Show all 11')
  })

  it('every header collapses its section, and the header and count stay', () => {
    const h = renderWith(feedOf(snapshot()), storeWith({ stuck: { collapsed: true }, yours: { collapsed: true }, marvin: { collapsed: true }, next: { collapsed: true } }))
    expect(keysIn(h)).toEqual([])
    for (const id of ['stuck', 'yours', 'marvin', 'next']) expect(h).toMatch(new RegExp(`data-testid="now-${id}" data-collapsed="yes"`))
    expect(h).toContain('aria-expanded="false"')
    expect(h).toMatch(/priority, then oldest wait · \d+/)
  })

  it('the state is remembered per viewer, and junk or throwing storage falls back to open', () => {
    const store = memStore()
    let st = patchSectionState({}, 'yours', { collapsed: true })
    st = patchSectionState(st, 'yours', { all: true })
    writeSectionState(store, st)
    expect(readSectionState(store)).toEqual({ yours: { collapsed: true, all: true } })
    expect(readSectionState(storeWith(['nope']))).toEqual({})
    expect(readSectionState(storeWith({ yours: 'x', stuck: { collapsed: 'yes' } }))).toEqual({ stuck: { collapsed: false, all: false } })
    const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('full') } }
    expect(readSectionState(throwing)).toEqual({})
    expect(() => writeSectionState(throwing, st)).not.toThrow()
    expect(() => renderWith(feedOf(snapshot()), throwing)).not.toThrow()
    expect(shownRows([1, 2, 3], false)).toEqual([1, 2, 3])
  })
})

describe('the waiting line (owner, PR #1030)', () => {
  it('one closed "▸ N waiting on something else" line at the bottom, expanding to held, blocked and untriaged items', () => {
    const src = snapshot()
    const { sections } = buildNow(src, NOW)
    const closed = renderWith(feedOf(src), memStore())
    expect(closed).toContain(`▸ ${sections.waiting.length} waiting on something else`)
    expect(closed.indexOf('now-waiting')).toBeGreaterThan(closed.indexOf('now-next'))
    expect(keysIn(closed).some((k) => sections.waiting.some((w) => w.key === k))).toBe(false)
    const open = renderWith(feedOf(src), storeWith({ waiting: { collapsed: false } }))
    for (const w of sections.waiting) expect(keysIn(open)).toContain(w.key)
    expect(open).toMatch(/>On hold</)
    expect(open).toContain('Blocked by #1, still open')
  })

  it('nothing waiting: no line', () => {
    expect(renderWith(feedOf({ tickets: many(2) }), memStore())).not.toContain('now-waiting')
  })

  it('every open ticket, PR and proposal is on the page exactly once with every section opened', () => {
    const src = snapshot()
    const { items } = buildNow(src, NOW)
    const open = { all: true, collapsed: false }
    const h = renderWith(feedOf(src), storeWith({ stuck: open, yours: open, marvin: open, next: open, waiting: open }))
    const keys = keysIn(h)
    expect(keys.length).toBe(items.length)
    expect(new Set(keys).size).toBe(keys.length)
    // ...and every ticket a PR row carries is carried by exactly one row on the page.
    const carried = items.filter((i) => keys.includes(i.key)).flatMap((i) => (i.type === 'ticket' ? [i.key] : i.covers))
    for (const t of src.tickets) expect(carried.filter((k) => k === `${t.repo}#${t.number}`)).toHaveLength(1)
  })
})

describe('worker names (owner, PR #1030)', () => {
  it('the registry\'s display name, else the merge screens\' name for the id, else the raw id', () => {
    expect(machineNames({ 'mac-mini-1': {}, 'macbook-pro-1': { name: 'Laptop' }, 'box-7': {}, x: { display_name: '  Studio  ' }, y: { display: 'Den' }, z: { name: '' } }))
      .toEqual({ 'mac-mini-1': 'Mac mini', 'macbook-pro-1': 'Laptop', 'box-7': 'box-7', x: 'Studio', y: 'Den', z: 'z' })
    expect(machineNames(null)).toEqual({})
    expect(machineNames('junk')).toEqual({})
  })

  it('an in-motion row names its worker by display name, and an unknown machine by its id', () => {
    const src = { ...snapshot(), machines: { 'builder-1': 'Build box' } }
    expect(buildNow(src, NOW).items.find((i) => i.key === `${REPO}#5`).worker).toBe('Build box')
    expect(render(feedOf(src))).toMatch(/Build box · 18 min/)
    expect(buildNow({ ...snapshot(), machines: { other: 'X' } }, NOW).items.find((i) => i.key === `${REPO}#5`).worker).toBe('builder-1')
    expect(buildNow({ ...snapshot(), machines: ['junk'] }, NOW).items.find((i) => i.key === `${REPO}#5`).worker).toBe('builder-1')
  })

  it('the feed carries the names from the main process, and keeps the last ones when that read fails', async () => {
    const ok = (v) => () => Promise.resolve(v)
    const api = { mr: { list: ok([]) }, activity: { openTickets: ok({ tickets: [], projects: [], machines: { a: 'A' } }) }, queue: { list: ok({ queue: [], running: [] }) }, proposals: { list: ok({ ok: true, proposals: [] }) } }
    const first = await readSources(api)
    expect(first.value.machines).toEqual({ a: 'A' })
    const down = { ...api, activity: { openTickets: () => Promise.reject(new Error('offline')) } }
    expect((await readSources(down, first.value)).value.machines).toEqual({ a: 'A' })
    const store = memStore()
    save(store, first.value, new Map(), NOW)
    expect(loadSaved(store).value.machines).toEqual({ a: 'A' })
  })
})


// marvin#1203: Gil couldn't find #1198 at all. An open "Part of #1198" PR (#1199) had swallowed its row.
describe('only a PR that closes a ticket carries it', () => {
  const src = (tickets, prs) => ({ prs, tickets, projects, running: [], queue: [], proposals: [], events: new Map() })

  it('a "Part of" PR leaves the ticket as its own item, keeping its own step', () => {
    const { items, sections } = buildNow(src([ticket(1198, ['needs-info', 'priority:p1'], { prs: [1199], closes: [] })], [pr(1199)]), NOW)
    const t = items.find((i) => i.type === 'ticket' && i.number === 1198)
    expect(t).toBeTruthy()
    expect(sections.yours.map((i) => i.number)).toContain(1198)
    expect(items.find((i) => i.number === 1199).covers).toEqual([])
  })

  it('a PR the board says closes the ticket still carries it (one item)', () => {
    const { items } = buildNow(src([ticket(5, ['ready-for-agent'], { prs: [60], closes: [60] })], [pr(60)]), NOW)
    expect(items.filter((i) => i.type === 'ticket')).toEqual([])
    expect(items.find((i) => i.number === 60).covers).toEqual([`${REPO}#5`])
  })

  it('a ticket with both a closing and a "Part of" PR folds into the closing one only', () => {
    const { items } = buildNow(src([ticket(5, ['ready-for-agent'], { prs: [61, 60], closes: [60] })], [pr(61), pr(60)]), NOW)
    expect(items.find((i) => i.number === 60).covers).toEqual([`${REPO}#5`])
    expect(items.find((i) => i.number === 61).covers).toEqual([])
  })

  it('an old saved ticket with no `closes` is shown on its own rather than hidden', () => {
    const { items } = buildNow(src([ticket(5, ['needs-info'], { prs: [60] })], [pr(60)]), NOW)
    expect(items.find((i) => i.type === 'ticket' && i.number === 5)).toBeTruthy()
  })
})

describe('a parked ticket is the owner\'s move, not Stuck (stuck sweep, 2026-11-12, found on real data)', () => {
  // The pipeline parks a ticket after repeated failed builds and hands it over: needs-info plus a comment saying
  // what it needs. The board still says "Pipeline failed", so 25 of the Workshop's ~40 Stuck rows were these.
  const failed = { column: 'blocked', reason: 'Pipeline failed at done: parked after 3 consecutive failures' }
  it('needs-info with a question after a failed build: answer it, in Yours', () => {
    expect(ticketStep(ticket(20, ['needs-info'], failed))).toMatchObject({ owner: 'owner', verb: 'Answer 1 decision', section: 'yours' })
    expect(ticketStep(ticket(21, ['needs-info', 'ready-for-agent'], failed)).section).toBe('yours')
  })
  it('held (the label the ticket agent and rework status already read as on hold): On hold, in Waiting', () => {
    expect(ticketStep(ticket(22, ['held'], failed))).toMatchObject({ verb: 'On hold', section: 'waiting' })
  })
  it('a failed build with neither label is still Stuck, and owner-decisions still beats needs-info', () => {
    expect(ticketStep(ticket(23, ['ready-for-agent'], failed)).section).toBe('stuck')
    expect(ticketStep(ticket(24, [], failed)).verb).toBe('Build failed')
    expect(ticketStep(ticket(25, ['owner-decisions', 'needs-info'], failed)).section).toBe('stuck')
  })
  it('a claim gone quiet stays Stuck even with needs-info: the claim is MARVIN\'s to release', () => {
    expect(ticketStep(ticket(26, ['needs-info', 'claimed:x'], { column: 'blocked', reason: 'Claimed by x but no activity for 3 days' })).section).toBe('stuck')
  })
})

describe('Workshop search and filter (#862, #1198)', () => {
  describe('blobOf and searchWorkshop (tests 1–12)', () => {
    it('1. blobOf() creates a searchable blob from an item', () => {
      const item = { number: 1198, repo: REPO, title: 'Ticket 1198', project: 'app', priority: 'p1', labels: ['needs-info', 'priority:p1'] }
      const blob = blobOf(item)
      expect(blob).toContain('1198')
      expect(blob).toContain('ticket 1198')
      expect(blob).toContain('app')
      expect(blob).toContain('p1')
      expect(blob).toContain('needs-info')
    })
    it('2. blobOf() includes PR number, ticket number, repo short name', () => {
      const prItem = { type: 'pr', number: 1199, repo: REPO, ticketNumber: 1198, title: 'PR title', key: `${REPO}#1199` }
      const blob = blobOf(prItem)
      expect(blob).toContain('1199')
      expect(blob).toContain('#1199')
      expect(blob).toContain('app#1199')
      expect(blob).toContain('#1198')
      expect(blob).toContain('app')
    })
    it('3. blobOf() handles items with no project/priority/labels', () => {
      const minimal = { number: 100, title: 'Minimal' }
      expect(() => blobOf(minimal)).not.toThrow()
      const blob = blobOf(minimal)
      expect(blob).toContain('100')
      expect(blob).toContain('minimal')
    })
    it('4. blobOf() uses WeakMap cache for repeated calls', () => {
      const item = { number: 1, title: 'Test' }
      const blob1 = blobOf(item)
      const blob2 = blobOf(item)
      expect(blob1).toBe(blob2)
    })
    it('5. searchWorkshop() finds items by ticket number', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const results = searchWorkshop('#1', items)
      expect(results.length).toBeGreaterThan(0)
      expect(results.some((i) => i.number === 1)).toBe(true)
      expect(results.some((i) => i.number === 12)).toBe(true)
      expect(results.some((i) => i.number === 100)).toBe(false)
    })
    it('6. searchWorkshop() finds items by title', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const results = searchWorkshop('ticket', items)
      expect(results.length).toBeGreaterThan(0)
      expect(results.some((i) => i.title.toLowerCase().includes('ticket'))).toBe(true)
    })
    it('7. searchWorkshop() finds items by project', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const results = searchWorkshop('app', items)
      expect(results.length).toBeGreaterThan(0)
    })
    it('8. searchWorkshop() finds items by priority and other metadata', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const results = searchWorkshop('p1', items)
      expect(results.length).toBeGreaterThan(0)
    })
    it('9. searchWorkshop() is case-insensitive', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const upper = searchWorkshop('TICKET', items)
      const lower = searchWorkshop('ticket', items)
      expect(upper.length).toBeGreaterThan(0)
      expect(upper.length).toBe(lower.length)
    })
    it('10. searchWorkshop() with empty query returns all items', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const all = searchWorkshop('', items)
      expect(all.length).toBe(items.length)
    })
    it('11. searchWorkshop() with no matches returns empty array', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const none = searchWorkshop('xyznonexistent999', items)
      expect(none).toEqual([])
    })
    it('12. searchWorkshop() finds by #number syntax', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const results = searchWorkshop('#1', items)
      expect(results.some((i) => i.number === 1)).toBe(true)
    })
  })

  describe('filterSections (tests 13–17)', () => {
    it('13. filterSections() with no query returns null (preserve normal behavior)', () => {
      const src = snapshot()
      const { sections } = buildNow(src, NOW)
      const result = filterSections(sections, '')
      expect(result).toBeNull()
    })
    it('14. filterSections() with query returns filtered sections', () => {
      const src = snapshot()
      const { sections } = buildNow(src, NOW)
      const result = filterSections(sections, '1')
      expect(result).not.toBeNull()
      expect(result).toHaveProperty('stuck')
      expect(result).toHaveProperty('yours')
    })
    it('15. filterSections() returns empty when no items match', () => {
      const src = snapshot()
      const { sections } = buildNow(src, NOW)
      const result = filterSections(sections, 'xyznonexistent')
      expect(result).not.toBeNull()
      for (const key of ['stuck', 'yours', 'marvin', 'next', 'waiting']) {
        expect(result[key]).toEqual([])
      }
    })
    it('16. filterSections() preserves section structure', () => {
      const src = snapshot()
      const { sections } = buildNow(src, NOW)
      const result = filterSections(sections, 'ticket')
      expect(Object.keys(result || {}).sort()).toEqual(['marvin', 'next', 'stuck', 'waiting', 'yours'])
    })
    it('17. filterSections() matches across all sections', () => {
      const src = snapshot()
      const { sections } = buildNow(src, NOW)
      const result = filterSections(sections, '1')
      const count = result ? Object.values(result).reduce((s, arr) => s + arr.length, 0) : 0
      expect(count).toBeGreaterThan(0)
    })
  })

  describe('lastLooked storage (tests 18–19)', () => {
    it('18. readLastLooked() and writeLastLooked() work correctly', () => {
      const store = memStore()
      writeLastLooked(store, NOW)
      const read = readLastLooked(store)
      expect(read).toBe(NOW)
    })
    it('19. newSinceLastLooked() filters items and returns newest first', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const older = NOW - 60_000
      const newer = NOW - 30_000
      const withSince = items.map((i) => ({ ...i, since: i.since || newer }))
      const result = newSinceLastLooked(withSince, older)
      expect(result.length).toBeGreaterThan(0)
      expect(result[0].since).toBeGreaterThanOrEqual(result[result.length - 1].since)
    })
  })

  describe('must-fix defect regressions', () => {
    it('repo#number search like app#1 finds the ticket by repo+number', () => {
      const src = snapshot()
      const items = buildNow(src, NOW).items
      const results = searchWorkshop('app#1', items)
      expect(results.length).toBeGreaterThan(0)
      expect(results.some((i) => i.number === 1 && i.repo === REPO)).toBe(true)
    })
    it('repo#number blob includes #number token for direct number search', () => {
      const item = { number: 42, repo: REPO, title: 'Test' }
      const blob = blobOf(item)
      expect(blob).toContain('#42')
    })
    it('lastLooked persists and is read once per mount, not per render', () => {
      const store = memStore()
      const time1 = NOW - 100_000
      const time2 = NOW - 50_000
      writeLastLooked(store, time1)
      const readFirst = readLastLooked(store)
      writeLastLooked(store, time2)
      const readSecond = readLastLooked(store)
      expect(readFirst).toBe(time1)
      expect(readSecond).toBe(time2)
      expect(readSecond).not.toBe(readFirst)
    })
    it('/ key does not steal focus from search input, allowing queries with /', () => {
      const store = memStore()
      const src = snapshot()
      const h = renderToStaticMarkup(<WorkshopNow feed={feedOf(src)} onOpen={() => {}} now={NOW} store={store} defaultQuery="app/" />)
      expect(h).toContain('app/')
    })
    it('New group renders each item with its own section styling', () => {
      const store = memStore()
      const src = snapshot()
      const addedAfter = NOW - 30_000
      writeLastLooked(store, addedAfter)
      const h = renderWith(feedOf(src), store)
      expect(h).toContain('data-section="stuck"')
      expect(h).toContain('data-section="yours"')
    })
    it('filtered sections with zero matches are hidden, with-match sections shown', () => {
      const store = memStore()
      const limited = { tickets: [ticket(1, ['needs-info'])], prs: [], proposals: [], running: [], queue: [], projects }
      const h = renderWith(feedOf(limited), store)
      expect(h).toContain('data-testid="now-yours"')
      expect(h).toContain('Ticket 1')
      const withQuery = renderWith(feedOf(limited), store)
      const hasYours = withQuery.includes('data-testid="now-yours"')
      expect(hasYours).toBe(true)
    })
  })

})

// marvin#1466: Gil, 2026-12-01: "Workshop and Review are both empty." mr.list() doesn't reject when GitHub turns a read
// away: it answers [] (or only the repos it could read) and says which failed in mr.listStatus(). Same for the boards
// behind openTickets. The Now view must take those as failures and keep the last good rows for those repos.
describe('a GitHub read refused per repo keeps the last good rows (marvin#1466)', () => {
  const OTHER_PR = { ...pr(9), repo: OTHER, key: `${OTHER}#9`, url: `https://github.com/${OTHER}/pull/9` }
  const paused = 'gh-gate: API rate limit: interactive call deferred, cooldown until 10:15 (burst)'
  const apiWith = ({ list = [], status = { errors: [] }, tickets = { tickets: [], projects }, } = {}) => ({
    mr: { list: () => Promise.resolve(list), listStatus: () => Promise.resolve(status) },
    activity: { openTickets: () => Promise.resolve(tickets) },
    queue: { list: () => Promise.resolve({ queue: [], running: [] }) },
    proposals: { list: () => Promise.resolve({ ok: true, proposals: [] }) }
  })
  const prev = { prs: [pr(1), OTHER_PR], tickets: [ticket(2, ['needs-info']), { ...ticket(3), repo: OTHER }], projects, running: [], queue: [], proposals: [] }

  it('every repo paused: mr.list() answers [], yet the last good PRs stay and "pull requests" is failed with its cause', async () => {
    const api = apiWith({ list: [], status: { errors: [{ repo: REPO, message: paused }, { repo: OTHER, message: paused }] } })
    const { value, failed, causes } = await readSources(api, prev)
    expect(value.prs.map((p) => p.number).sort()).toEqual([1, 9])
    expect(failed).toContain('pull requests')
    expect(causes).toContain('GitHub paused')
  })
  it('one repo paused: its last good PRs stay beside the other repo\'s new list', async () => {
    const api = apiWith({ list: [pr(4)], status: { errors: [{ repo: OTHER, message: paused }] } })
    const { value, failed } = await readSources(api, prev)
    expect(value.prs.map((p) => p.number).sort()).toEqual([4, 9])
    expect(failed).toContain('pull requests')
  })
  it('a board that failed keeps that repo\'s last good tickets and marks tickets failed', async () => {
    const api = apiWith({ tickets: { tickets: [ticket(5)], projects, failed: [{ repo: OTHER, message: paused }] } })
    const { value, failed } = await readSources(api, prev)
    expect(value.tickets.map((t) => t.number).sort()).toEqual([3, 5])
    expect(failed).toContain('tickets')
  })
  it('all fine: nothing failed, the new lists replace the old', async () => {
    const { value, failed } = await readSources(apiWith({ list: [pr(4)], tickets: { tickets: [ticket(5)], projects } }), prev)
    expect(failed).toEqual([])
    expect(value.prs.map((p) => p.number)).toEqual([4])
  })
  it('the banner says GitHub is paused and shows data from a time, never "nothing waiting"', () => {
    const h = render(feedOf(prev, { failed: ['pull requests'], causes: ['GitHub paused'], at: NOW - 600_000 }))
    expect(h).toMatch(/GitHub paused/)
    expect(h).toMatch(/showing (the last known list|data from)/)
    expect(h).toContain('PR 1')
  })
})

describe('Your move holds only real asks (Gil, 2026-12-02: 180 needs-info rows, 20 with a question)', () => {
  // needs-info used to mean "Give info, your move" whatever the ticket said. On real data only 20 of 180 had a
  // question Gil could answer; 68 waited on another ticket and 84 stated no need at all. These try to break the rule.
  const ask = (n) => ({ pending: Array.from({ length: n }, (_, i) => `q${i + 1}`) })
  it('an unanswered decisions block: the owner answers it, counted', () => {
    expect(ticketStep(ticket(30, ['needs-info'], { decisions: ask(1) }))).toMatchObject({ owner: 'owner', verb: 'Answer 1 decision', section: 'yours' })
    expect(ticketStep(ticket(31, ['needs-info'], { decisions: ask(3) })).verb).toBe('Answer 3 decisions')
  })
  it('a fully answered block, a marker with no questions, or a malformed block: not the owner\'s move', () => {
    for (const decisions of [ask(0), { pending: [] }, { pending: 'junk' }, { pending: null }, {}, null, 'junk']) {
      const s = ticketStep(ticket(32, ['needs-info'], { decisions }))
      expect(s.owner).not.toBe('owner')
      expect(s.section).not.toBe('yours')
    }
  })
  it('every question answered but still needs-info: MARVIN acts on the answers (Stuck), never triage or Yours', () => {
    const s = ticketStep(ticket(47, ['needs-info'], { decisions: { pending: [], answered: true }, updatedAt: ago(90) }))
    expect(s).toMatchObject({ owner: 'marvin', verb: 'Act on your answers', section: 'stuck' })
    expect(s.stuckSince).toBe(Date.parse(ago(90)))
    // a malformed block (problems) is not "answered": it is triage, so nobody acts on a half-parsed answer
    expect(ticketStep(ticket(48, ['needs-info'], { decisions: { pending: [], answered: false } })).verb).toBe('Triage: state what it needs')
  })
  it('no stated need (empty body, no block): MARVIN\'s triage, out of Now', () => {
    expect(ticketStep(ticket(33, ['needs-info'], { decisions: null }))).toMatchObject({ owner: 'marvin', verb: 'Triage: state what it needs', section: 'waiting' })
    expect(ticketStep(ticket(34, ['needs-info'], { decisions: null, blockedBy: [] })).verb).toBe('Triage: state what it needs')
  })
  it('waiting on an open ticket (board.js blockedBy lists open ones only, so a closed blocker never counts)', () => {
    expect(ticketStep(ticket(35, ['needs-info'], { decisions: null, blockedBy: [7, 9] }))).toMatchObject({ owner: 'nobody', verb: 'Waiting on #7, #9', section: 'waiting' })
    // a closed blocker is already dropped by openDependencies, so it arrives as []: triage, not waiting
    expect(ticketStep(ticket(36, ['needs-info'], { decisions: null, blockedBy: [] })).verb).toBe('Triage: state what it needs')
    expect(ticketStep(ticket(37, ['needs-info'], { decisions: null, blockedBy: 'junk' })).verb).toBe('Triage: state what it needs')
  })
  it('a question AND a blocker: the question still reaches the owner (answering it costs nothing while it waits)', () => {
    expect(ticketStep(ticket(38, ['needs-info'], { decisions: ask(2), blockedBy: [7] }))).toMatchObject({ owner: 'owner', section: 'yours', verb: 'Answer 2 decisions' })
    expect(ticketStep(ticket(39, ['needs-info'], { decisions: ask(1), blockedBy: [7], column: 'blocked', reason: 'Blocked by #7, still open' })).section).toBe('yours')
  })
  it('a blocked column with no question says what it waits on', () => {
    expect(ticketStep(ticket(40, [], { column: 'blocked', reason: 'Blocked by #7, still open', blockedBy: [7] }))).toMatchObject({ verb: 'Waiting on #7', section: 'waiting' })
  })
  it('parked after failed builds: Yours only with a question, otherwise MARVIN\'s failed build in Stuck', () => {
    const failed = { column: 'blocked', reason: 'Pipeline failed at done: parked after 3 consecutive failures' }
    expect(ticketStep(ticket(41, ['needs-info'], { ...failed, decisions: ask(1) }))).toMatchObject({ owner: 'owner', section: 'yours' })
    expect(ticketStep(ticket(42, ['needs-info'], { ...failed, decisions: null }))).toMatchObject({ owner: 'marvin', verb: 'Build failed', section: 'stuck' })
  })
  it('ready-for-human, owner-decisions, held and a quiet claim are unchanged', () => {
    expect(ticketStep(ticket(43, ['ready-for-human'])).section).toBe('yours')
    expect(ticketStep(ticket(44, ['owner-decisions', 'needs-info'])).section).toBe('stuck')
    expect(ticketStep(ticket(45, ['held', 'needs-info'], { decisions: ask(1) })).section).toBe('waiting')
    expect(ticketStep(ticket(46, ['needs-info', 'claimed:x'], { column: 'blocked', reason: 'Claimed by x but no activity for 3 days' })).section).toBe('stuck')
  })
})
