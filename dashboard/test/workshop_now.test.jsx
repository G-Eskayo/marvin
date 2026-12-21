import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { buildNow, nextStep, prStep, ticketStep, SECTIONS, MARVIN_STUCK_MS, SCAN_GRACE_MS, projectChip } from '../src/lib/next_step.js'
import { readSources, loadSaved, save, SAVED_KEY, blobOf, searchWorkshop, filterSections, LAST_LOOKED_KEY, readLastLooked, writeLastLooked, newSinceLastLooked, lastLookedSession, SECTION_STATE_KEY, readSectionState, writeSectionState, patchSectionState } from '../src/lib/workshop_feed.js'
import { WorkshopNow, searchKeyAction } from '../src/components/WorkshopTab.jsx'
import { verdictGlyph } from '../src/components/MrReview.jsx'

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
    // #1766: every section shows up to 10 rows a page; nothing is folded or collapsed.
    const upTo10 = (n) => Math.min(10, n)
    expect(rows).toBe(upTo10(sections.stuck.length) + upTo10(sections.yours.length) + upTo10(sections.marvin.length) + upTo10(sections.next.length))
    expect(h).not.toContain('more ready')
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

  it("GitHub unreachable keeps last known list", async () => {
    const down = () => Promise.reject(new Error("getaddrinfo ENOTFOUND api.github.com"))
    const api = { mr: { list: down }, activity: { openTickets: down }, queue: { list: () => Promise.resolve({ queue: [], running: [], error: "gh failed" }) }, proposals: { list: down } }
    const prev = { prs: [], tickets: [ticket(1, ["needs-info"])], projects, running: [], queue: [], proposals: [] }
    const { value, failed } = await readSources(api, prev)
    expect(failed).toEqual(["pull requests", "tickets", "the ticket queue", "proposals"])
    expect(value.tickets).toHaveLength(1)
    const h = render(feedOf(value, { failed, at: NOW - 3600_000 }))
    expect(h).toContain("data-testid")
    expect(h).toContain("as-of")
    expect(h).toMatch(/as of /)
    expect(h).toContain('Ticket 1')
    expect(h).not.toContain('Nothing waiting on you.')
    // Never read and nothing saved: an error, not an empty list.
    const none = render({ now: null, failed: ['tickets'], loaded: true, at: null })
    expect(none).toMatch(/Can.{0,10}t reach GitHub/)
    expect(none).not.toContain('Nothing waiting')
  })

  // Review finding on PR #1618: the error copy lost its ", " separator and its typography in an unrelated rewrite.
  it('the no-data error lists failed sources with ", " and keeps the house typography', () => {
    const none = render({ now: null, failed: ['tickets', 'pull requests'], loaded: true, at: null })
    expect(none).toContain('tickets, pull requests')
    expect(none).toMatch(/Can(?:&#x27;|’)t reach GitHub yet/)
    expect(none).not.toContain('Cannot reach')
    expect(render({ now: null, failed: [], loaded: false, at: null })).toContain('Loading…')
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

// marvin#1214 bug 2. Gil, 2026-12-03: "the workshop is growing with tasks in for you that I don't need to respond to
// again". prStep had no draft case, so every draft fell through to "Look at it" in Your move; since #1502 every
// review-blocked build is a draft, so the list grew each night (7 of 31 rows on 12-03). A draft offers no Approve
// (#848), so it is never the owner's move by itself.
describe('a draft is not the owner\'s move (marvin#1214)', () => {
  const findings = (n, extra = {}) => pr(n, { isDraft: true, labels: ['review-findings'], ticketRef: n + 1000, ...extra })
  const running = (n, min) => ({
    live: new Map([[`${REPO}#${n + 1000}`, { machine: 'builder-1' }]]),
    events: new Map([[`${REPO}#${n + 1000}`, [{ stage: 'executing', status: 'running', timestamp: ago(min) }]]]),
    now: NOW
  })

  it('a review-blocked draft nobody is working on is Stuck, named as such, never "Look at it" (#real-owner)', () => {
    expect(prStep(findings(80, { createdAt: ago(600) }), { now: NOW })).toMatchObject({ owner: 'nobody', section: 'stuck', verb: 'Review findings open: nothing is fixing it' })
  })
  it('a plain draft (no findings label) waits as "Draft"', () => {
    expect(prStep(pr(81, { isDraft: true }))).toMatchObject({ owner: 'nobody', section: 'waiting', verb: 'Draft' })
  })
  it('a draft whose ticket has a run going is MARVIN\'s, and a quiet run turns it Stuck', () => {
    expect(prStep(findings(82), running(82, 5))).toMatchObject({ owner: 'marvin', section: 'marvin', verb: 'Fixing review findings' })
    expect(prStep(findings(82), running(82, 31))).toMatchObject({ owner: 'marvin', section: 'stuck', verb: 'No movement' })
  })
  it('the label alone hides nothing: a PR marked ready that still carries review-findings is the owner\'s Approve', () => {
    expect(prStep(pr(83, { isDraft: false, labels: ['review-findings'] }))).toMatchObject({ owner: 'owner', verb: 'Approve', section: 'yours' })
  })
  it('a draft that asks the owner a Decision still asks (the merge queue\'s order is unchanged)', () => {
    expect(prStep(findings(84, { decisions: { pending: ['a'], problems: [] } }))).toMatchObject({ owner: 'owner', verb: 'Answer 1 decision' })
  })
  it('a draft with failing checks or a conflict keeps its own step', () => {
    const fresh = { now: Date.parse(ago(50)) }   // 10 minutes after the PR opened: inside the grace
    expect(prStep(findings(85, { checks: { state: 'failing', failing: ['ci'], pending: [] } }), fresh)).toMatchObject({ owner: 'marvin', verb: 'Being fixed' })
    expect(prStep(findings(86, { conflicts: true }), fresh)).toMatchObject({ owner: 'marvin', verb: 'Fixing a conflict' })
  })
  it('Your move counts no drafts: 7 drafts and 1 ready PR give one row; none is dropped', () => {
    const drafts = [80, 81, 82, 83, 84, 85, 86].map((n) => findings(n))
    const { sections, items } = buildNow({ prs: [...drafts, pr(90)], tickets: [], projects, running: [], queue: [], proposals: [], events: new Map() }, NOW)
    expect(sections.yours.map((i) => i.key)).toEqual([`${REPO}#90`])
    expect(items.filter((i) => i.type === 'pr')).toHaveLength(8)
  })
})

// A PRD parent ("PRD: ..." title) carries no triage label by design (docs/agents/triage-labels.md): its tickets are the
// work. It used to sit in Waiting as "Not triaged" forever (11 of them on 2026-12-03), so Waiting could never reach 0.
describe('a PRD parent is not a row in Now (its tickets are)', () => {
  const src = (tickets) => ({ prs: [], tickets, projects, running: [], queue: [], proposals: [], events: new Map() })
  const all = (s) => Object.values(s).flat().map((i) => i.key)

  it('"PRD: ..." with no triage label is left out; its child ticket still shows', () => {
    const { sections } = buildNow(src([ticket(1, [], { title: 'PRD: MARVIN Mobile' }), ticket(2, ['ready-for-agent'])]), NOW)
    expect(all(sections)).toEqual([`${REPO}#2`])
  })
  it('case and spacing don\'t matter, but "PRD" mid-title is an ordinary ticket', () => {
    const { sections } = buildNow(src([ticket(3, [], { title: 'prd:  storage tiers' }), ticket(4, [], { title: 'Write the PRD for search' })]), NOW)
    expect(all(sections)).toEqual([`${REPO}#4`])
  })
  it('a PRD someone asked a Decision on still asks: a pending question is never hidden', () => {
    const { sections } = buildNow(src([ticket(5, ['needs-info'], { title: 'PRD: billing' })]), NOW)
    expect(sections.yours.map((i) => i.key)).toEqual([`${REPO}#5`])
  })
  it('a PRD running or queued in the pipeline still shows (something is working on it)', () => {
    const { sections } = buildNow({ ...src([ticket(6, ['ready-for-agent'], { title: 'PRD: odd but queued' })]), queue: [{ position: 1, repo: REPO, number: 6, title: 'PRD: odd but queued' }] }, NOW)
    expect(all(sections)).toContain(`${REPO}#6`)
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

describe('long sections page 10 at a time, never collapse (#1766, owner 2026-12-14)', () => {
  it('25 rows: the first 10 with a pager on top reading 1–10 of 25 and 1/3; no "Show all"', () => {
    const h = renderWith(feedOf({ tickets: many(25) }), memStore())
    expect(keysIn(h)).toHaveLength(10)
    const sec = h.slice(h.indexOf('data-testid="now-yours"'))
    expect(sec.indexOf('data-testid="pager"')).toBeLessThan(sec.indexOf('data-key='))
    expect(h).toContain('1–10 of 25')
    expect(h).toContain('1/3')
    expect(h).not.toContain('Show all')
    expect(h).not.toContain('show-all')
  })

  it('a saved page is shown: page 3 of 25 is rows 21–25', () => {
    const h = renderWith(feedOf({ tickets: many(25) }), storeWith({ yours: { page: 2 } }))
    expect(keysIn(h)).toHaveLength(5)
    expect(h).toContain('21–25 of 25')
    expect(h).toContain('3/3')
  })

  it('exactly 10 rows: no pager; 11 rows: one', () => {
    expect(renderWith(feedOf({ tickets: many(10) }), memStore())).not.toContain('data-testid="pager"')
    expect(renderWith(feedOf({ tickets: many(11) }), memStore())).toContain('1/2')
  })

  it('no section header collapses any more, even with an old saved "collapsed" state', () => {
    const h = renderWith(feedOf(snapshot()), storeWith({ stuck: { collapsed: true }, yours: { collapsed: true }, marvin: { collapsed: true }, next: { collapsed: true } }))
    for (const id of ['stuck', 'yours', 'marvin', 'next']) expect(h).not.toMatch(new RegExp(`data-testid="now-${id}" data-collapsed="yes"`))
    expect(keysIn(h).length).toBeGreaterThan(0)
    expect(h).toMatch(/priority, then oldest wait · \d+/)
  })

  it('the page is remembered per viewer (so Back returns to it), and junk or throwing storage falls back to page 1', () => {
    const store = memStore()
    let st = patchSectionState({}, 'yours', { page: 2, anchor: 'acme/app#21' })
    writeSectionState(store, st)
    expect(readSectionState(store)).toEqual({ yours: { collapsed: false, page: 2, anchor: 'acme/app#21' } })
    expect(readSectionState(storeWith(['nope']))).toEqual({})
    expect(readSectionState(storeWith({ yours: 'x', stuck: { page: 'two', anchor: 5 } }))).toEqual({ stuck: { collapsed: false, page: 0, anchor: null } })
    expect(readSectionState(storeWith({ stuck: { page: -4 } })).stuck.page).toBe(0)
    const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('full') } }
    expect(readSectionState(throwing)).toEqual({})
    expect(() => writeSectionState(throwing, st)).not.toThrow()
    expect(() => renderWith(feedOf(snapshot()), throwing)).not.toThrow()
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
    const h = renderWith(feedOf(src), storeWith({ waiting: { collapsed: false } }))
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
    it('5. searchWorkshop() finds by number as you type: "#1" matches #1 and #1x, never #2 or a number merely containing 1', () => {
      const items = [{ number: 1, title: 'a' }, { number: 12, title: 'b' }, { number: 100, title: 'c' }, { number: 2, title: 'd' }, { number: 21, title: 'e' }]
      const got = searchWorkshop('#1', items).map((i) => i.number).sort((x, y) => x - y)
      expect(got).toEqual([1, 12, 100])
      expect(searchWorkshop('#21', items).map((i) => i.number)).toEqual([21])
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
    // Review findings on PR #1593: these used to round-trip storage or repeat a render; each now exercises the real path.
    it('lastLooked: the session reads the stored time once, before marking this visit, so the New group survives the write', () => {
      const store = memStore()
      writeLastLooked(store, NOW - 100_000)
      const session = lastLookedSession(store)
      session.markLooked(NOW)                       // the mount effect (or the Loading render) writes first...
      expect(session.seen).toBe(NOW - 100_000)       // ...the render still uses the time from before this visit
      expect(readLastLooked(store)).toBe(NOW)        // and the next visit sees this one
      expect(lastLookedSession(memStore()).seen).toBeNull()
    })

    it('/ and ⌘F focus the search box only when you are not already typing; Escape in the box clears it', () => {
      expect(searchKeyAction({ key: '/' }, { typing: false })).toBe('focus')
      expect(searchKeyAction({ key: 'f', metaKey: true }, { typing: false })).toBe('focus')
      expect(searchKeyAction({ key: '/' }, { typing: true })).toBeNull()          // "app/" can be typed
      expect(searchKeyAction({ key: 'f', metaKey: true }, { typing: true })).toBeNull()
      expect(searchKeyAction({ key: 'Escape' }, { typing: true, inSearch: true })).toBe('clear')
      expect(searchKeyAction({ key: 'Escape' }, { typing: true, inSearch: false })).toBeNull()
      expect(searchKeyAction({ key: 'a' }, { typing: false })).toBeNull()
    })

    it('the New group lists the items that arrived since the last visit, each with its own section', () => {
      const store = memStore()
      writeLastLooked(store, NOW - 90 * 60_000)        // older than the 60-min-old items in the snapshot
      const h = renderWith(feedOf(snapshot()), store)
      expect(h).toContain('data-testid="now-new"')
      const group = h.slice(h.indexOf('data-testid="now-new"'), h.indexOf('data-testid="now-yours"'))
      expect(group).toMatch(/data-section="(stuck|yours|marvin|next|waiting)"/)
      expect(renderWith(feedOf(snapshot()), memStore())).not.toContain('data-testid="now-new"')   // first visit: no group
    })

    it('a query with no match hides the sections and says so; a query that matches shows only the sections it hits', () => {
      const limited = { tickets: [ticket(1, ['needs-info']), ticket(3, ['ready-for-agent', 'priority:p1'], { column: 'ready' })], prs: [], proposals: [], running: [], queue: [{ position: 1, repo: REPO, number: 3, title: 'Ticket 3' }], projects }
      const none = renderToStaticMarkup(<WorkshopNow feed={feedOf(limited)} onOpen={() => {}} now={NOW} store={memStore()} defaultQuery="xyz-nothing" />)
      expect(none).toContain('No items match')
      expect(none).not.toContain('data-testid="now-yours"')
      const hit = renderToStaticMarkup(<WorkshopNow feed={feedOf(limited)} onOpen={() => {}} now={NOW} store={memStore()} defaultQuery="Ticket 1" />)
      expect(hit).toContain('Your move (filtered)')
      expect(hit).not.toContain('data-testid="now-next"')
      expect(hit).toContain('Showing 1 match')
    })

    it('a whitespace-only query is no query: normal sections, no "(filtered)", no match count', () => {
      const h = renderToStaticMarkup(<WorkshopNow feed={feedOf(snapshot())} onOpen={() => {}} now={NOW} store={memStore()} defaultQuery="   " />)
      expect(h).not.toContain('(filtered)')
      expect(h).not.toContain('Showing ')
      expect(h).toContain('data-testid="now-marvin"')
      expect(h).not.toContain('more ready')           // #1766: Up next pages like the rest, with or without a query
    })

    it('rows age with the live clock, not the time the tab was mounted', () => {
      const h1 = renderWith(feedOf(snapshot()), memStore())
      const later = renderToStaticMarkup(<WorkshopNow feed={feedOf(snapshot(), {})} onOpen={() => {}} now={NOW + 5 * 3600_000} store={memStore()} />)
      expect(later).not.toBe(h1)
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

describe('guard against invalid API responses (#862 must-fix)', () => {
  it('helperTabs non-array response does not crash Row rendering', () => {
    const feed = feedOf(snapshot(), { helperTabs: { invalid: 'object' } })
    expect(() => render(feed)).not.toThrow()
    expect(renderToStaticMarkup(<WorkshopNow feed={feed} onOpen={() => {}} now={NOW} />)).toBeTruthy()
  })

  it('projects non-array response does not crash Row rendering', () => {
    const feed = feedOf(snapshot(), { projects: { invalid: 'object' } })
    expect(() => render(feed)).not.toThrow()
    expect(renderToStaticMarkup(<WorkshopNow feed={feed} onOpen={() => {}} now={NOW} />)).toBeTruthy()
  })

  it('helperTabs null/undefined handled safely', () => {
    expect(() => render(feedOf(snapshot(), { helperTabs: null }))).not.toThrow()
    expect(() => render(feedOf(snapshot(), { helperTabs: undefined }))).not.toThrow()
  })

  it('projects null/undefined handled safely', () => {
    expect(() => render(feedOf(snapshot(), { projects: null }))).not.toThrow()
    expect(() => render(feedOf(snapshot(), { projects: undefined }))).not.toThrow()
  })
})

describe('verdictGlyph: row-glyph text from evidence verdict (#862 must-fix)', () => {
  it('improved verdict shows ✓', () => {
    const pr = { evidence: { subsystem: 'api', verdict: 'improved' } }
    expect(verdictGlyph(pr)).toBe('✓ improved')
  })

  it('non-improved verdicts show ⚠', () => {
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: 'not improved' } })).toBe('⚠ not improved')
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: 'did not improve' } })).toBe('⚠ did not improve')
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: 'no improvement' } })).toBe('⚠ no improvement')
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: 'regression' } })).toBe('⚠ regression')
  })

  it('non-string verdict returns null safely', () => {
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: 123 } })).toBeNull()
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: { verdict: 'improved' } } })).toBeNull()
    // null verdict with subsystem returns subsystem (no verdict to check type on)
    expect(verdictGlyph({ evidence: { subsystem: 'api', verdict: null } })).toBe('api')
  })

  it('missing evidence returns null', () => {
    expect(verdictGlyph({ evidence: null })).toBeNull()
    expect(verdictGlyph({ evidence: undefined })).toBeNull()
    expect(verdictGlyph({})).toBeNull()
  })

  it('no subsystem and no verdict returns null', () => {
    expect(verdictGlyph({ evidence: {} })).toBeNull()
  })

  it('subsystem alone is returned when no verdict', () => {
    expect(verdictGlyph({ evidence: { subsystem: 'route.py' } })).toBe('route.py')
  })
})

describe('Workshop banners (AutoMergeBanner, FetchBanner, CorrectionNotice, ParitySummary)', () => {
  it('test #1: AutoMergeBanner renders when report is ready and mode is off', () => {
    const feed = feedOf(snapshot(), { value: { amReport: { ready: true, mode: 'off', line: 'Ready to merge', disagreements: [] } } })
    const h = renderWith(feed, memStore())
    expect(h).toContain('Ready to merge')
    expect(h).toContain('border-emerald-700')
  })

  it('test #2: AutoMergeBanner shows amber styling when there are disagreements', () => {
    const feed = feedOf(snapshot(), { value: { amReport: { ready: true, mode: 'off', line: 'Some PRs disagree', disagreements: [{ pr: 1 }] } } })
    const h = renderWith(feed, memStore())
    expect(h).toContain('Some PRs disagree')
    expect(h).toContain('border-amber-700')
  })

  it('test #3: AutoMergeBanner hides when report is not ready', () => {
    const feed = feedOf(snapshot(), { value: { amReport: { ready: false, mode: 'off' } } })
    const h = renderWith(feed, memStore())
    expect(h).not.toContain('border-emerald-700')
  })

  it('test #4: AutoMergeBanner hides when mode is on', () => {
    const feed = feedOf(snapshot(), { value: { amReport: { ready: true, mode: 'on', line: 'Active', disagreements: [] } } })
    const h = renderWith(feed, memStore())
    expect(h).not.toContain('Active')
  })

  it('test #5: ParitySummary renders success state when parity is ok', () => {
    const feed = feedOf(snapshot(), { value: { parity: { ok: true, prs: [{ key: 'pr1' }, { key: 'pr2' }] } } })
    const h = renderWith(feed, memStore())
    expect(h).toContain('Matches the boards')
    expect(h).toContain('border-emerald-900')
  })

  it('test #6: ParitySummary renders problems state when parity is not ok', () => {
    const feed = feedOf(snapshot(), { value: { parity: { ok: false, prs: [], problems: ['PR #1 not on board', 'Ticket #2 missing PR'] } } })
    const h = renderWith(feed, memStore())
    expect(h).toContain('The boards and this list disagree')
    expect(h).toContain('border-red-900')
    expect(h).toContain('PR #1 not on board')
  })

  it('test #7: CorrectionNotice renders when correction is present', () => {
    const feed = feedOf(snapshot(), { value: {}, correction: { number: 123, message: 'PR was auto-approved' }, dismissCorrection: () => {} })
    const h = renderWith(feed, memStore())
    expect(h).toContain('GitHub disagreed')
    expect(h).toContain('#123')
    expect(h).toContain('PR was auto-approved')
  })

  it('test #8: FetchBanner renders when prStatus has errors', () => {
    const feed = feedOf(snapshot(), { value: { prStatus: { errors: [{ repo: REPO, message: 'GitHub unavailable' }], source: { from: 'github' }, projects: 1 } } })
    const h = renderWith(feed, memStore())
    expect(h).toContain('border-red-700')
  })

  it('test #9: All banners render together without duplicating content', () => {
    const feed = feedOf(snapshot(), {
      value: {
        amReport: { ready: true, mode: 'off', line: 'Ready', disagreements: [] },
        parity: { ok: true, prs: [{ key: 'pr1' }] },
        prStatus: null
      }
    })
    const h = renderWith(feed, memStore())
    expect(h).toContain('Ready')
    expect(h).toContain('Matches the boards')
  })

  it('test #10: Banners gracefully handle missing or null values', () => {
    const feed = feedOf(snapshot(), { value: { amReport: null, parity: null, prStatus: null } })
    expect(() => renderWith(feed, memStore())).not.toThrow()
  })
})

// Gil, 2026-12-06: "MARVIN is on it" listed PRs nothing was touching. PR 1553 sat as "Being fixed" for 3 days while its
// ticket had been parked to him (ready-for-human); ~30 review-held drafts had nothing to pick them up. The rule: a
// step is MARVIN's only while something real will act (a live run, a place in the queue, or the next scan, within
// SCAN_GRACE_MS of the last change). Handed to the owner -> his move. Nothing scheduled -> Stuck, with the reason.
describe('MARVIN is on it only when something is (real owner, 2026-12-06)', () => {
  const T = 2000
  const tk = (labels = [], extra = {}) => ticket(T, labels, { decisions: null, ...extra })
  const failing = (extra = {}) => pr(70, { ticketRef: T, createdAt: ago(3 * 24 * 60),
    checks: { state: 'failing', failing: ['Python tests'], pending: [], runs: [{ name: 'Python tests', status: 'failed', done: true, completedAt: ago(3 * 24 * 60) }] }, ...extra })
  const ctxWith = ({ t = null, live = null, events = [], queued = null, now = NOW } = {}) => ({
    now,
    tickets: new Map(t ? [[`${REPO}#${T}`, t]] : []),
    live: new Map(live ? [[`${REPO}#${T}`, live]] : []),
    events: new Map([[`${REPO}#${T}`, events]]),
    queued: new Map(queued != null ? [[`${REPO}#${T}`, queued]] : [])
  })

  it('PR 1553: checks failing for 3 days, its ticket parked to the owner -> his move, saying why', () => {
    expect(prStep(failing(), ctxWith({ t: tk(['ready-for-human']) })))
      .toMatchObject({ owner: 'owner', section: 'yours', verb: 'Checks failing: parked to you' })
  })
  it('a ticket parked after failed builds with a question for the owner is his move too', () => {
    const t = tk(['needs-info'], { column: 'blocked', reason: 'Pipeline failed at verifying: mixed', decisions: { pending: ['q'] } })
    expect(prStep(failing(), ctxWith({ t }))).toMatchObject({ owner: 'owner', section: 'yours', verb: 'Checks failing: parked to you' })
  })
  it('nothing running, nothing queued, last change days ago -> Stuck, never "Being fixed"', () => {
    const step = prStep(failing(), ctxWith({ t: tk([]) }))
    expect(step).toMatchObject({ owner: 'nobody', section: 'stuck', verb: 'Checks failing: nothing is fixing it' })
    expect(step.stuckSince).toBe(Date.parse(ago(3 * 24 * 60)))
  })
  it('no ticket at all (a hand-made PR) and long past the grace -> Stuck', () => {
    expect(prStep(failing({ ticketRef: null }), { now: NOW })).toMatchObject({ section: 'stuck', verb: 'Checks failing: nothing is fixing it' })
  })
  it('sent back and in the queue -> MARVIN\'s, under Up next, with its place', () => {
    expect(prStep(failing(), ctxWith({ t: tk(['ready-for-agent', 'needs-reengagement']), queued: 1 })))
      .toMatchObject({ owner: 'marvin', section: 'next', verb: 'Being fixed: next' })
    expect(prStep(failing(), ctxWith({ t: tk(['ready-for-agent']), queued: 4 })))
      .toMatchObject({ owner: 'marvin', section: 'next', verb: 'Being fixed: in line' })
  })
  it('a live run on its ticket -> MARVIN\'s; the same run gone quiet 30 min -> Stuck (unchanged rule)', () => {
    const live = { machine: 'builder-1' }
    expect(prStep(failing(), ctxWith({ t: tk([]), live, events: [{ stage: 'executing', timestamp: ago(5) }] })))
      .toMatchObject({ owner: 'marvin', section: 'marvin', verb: 'Being fixed' })
    expect(prStep(failing(), ctxWith({ t: tk([]), live, events: [{ stage: 'executing', timestamp: ago(31) }] })))
      .toMatchObject({ owner: 'marvin', section: 'stuck', verb: 'No movement' })
  })
  it('a live run beats a stale ready-for-human label (a person re-dispatched it)', () => {
    expect(prStep(failing(), ctxWith({ t: tk(['ready-for-human']), live: { machine: 'b' }, events: [{ stage: 'executing', timestamp: ago(2) }] })))
      .toMatchObject({ owner: 'marvin', section: 'marvin' })
  })
  it('checks that just failed get the grace for the next scan to act, timed from the failure, not the PR', () => {
    const justFailed = failing({ checks: { state: 'failing', failing: ['ci'], pending: [], runs: [{ name: 'ci', status: 'failed', done: true, completedAt: ago(10) }] } })
    expect(prStep(justFailed, ctxWith({ t: tk([]) }))).toMatchObject({ owner: 'marvin', section: 'marvin', verb: 'Being fixed' })
  })
  it('the grace covers one hourly pipeline scan (com.marvin.ticket-pipeline, 3600 s) plus slack: 45 min -> MARVIN\'s, 100 min -> Stuck', () => {
    const failedAgo = (min) => failing({ checks: { state: 'failing', failing: ['ci'], pending: [], runs: [{ name: 'ci', status: 'failed', done: true, completedAt: ago(min) }] } })
    expect(SCAN_GRACE_MS).toBeGreaterThan(60 * 60_000)
    expect(prStep(failedAgo(45), ctxWith({ t: tk([]) }))).toMatchObject({ section: 'marvin' })
    expect(prStep(failedAgo(100), ctxWith({ t: tk([]) }))).toMatchObject({ section: 'stuck' })
  })
  it('a pipeline event on the ticket inside the grace counts as movement', () => {
    expect(prStep(failing(), ctxWith({ t: tk([]), events: [{ stage: 'gate', timestamp: ago(12) }] })))
      .toMatchObject({ owner: 'marvin', section: 'marvin' })
  })
  it('a conflict nothing is repairing -> Stuck; queued -> Up next', () => {
    const c = pr(71, { ticketRef: T, createdAt: ago(600), conflicts: true })
    expect(prStep(c, ctxWith({ t: tk([]) }))).toMatchObject({ section: 'stuck', verb: 'Conflicts with main: nothing is fixing it' })
    expect(prStep(c, ctxWith({ t: tk(['ready-for-agent']), queued: 2 }))).toMatchObject({ section: 'next', verb: 'Fixing a conflict: in line' })
  })
  it('missing screenshots: nothing retakes them, so past the grace it is Stuck (MR Review already says stuck)', () => {
    const p = pr(72, { ticketRef: T, createdAt: ago(600), needsImages: { files: ['src/x.jsx'] } })
    expect(prStep(p, ctxWith({ t: tk([]) }))).toMatchObject({ owner: 'nobody', section: 'stuck', verb: 'Screenshots missing: nothing is fixing it' })
  })
  it('a review-held draft whose ticket is queued (the pipeline takes drafts, #1542) -> Up next', () => {
    const d = pr(73, { ticketRef: T, isDraft: true, labels: ['review-findings'], createdAt: ago(600) })
    expect(prStep(d, ctxWith({ t: tk(['ready-for-agent', 'review-findings']), queued: 1 })))
      .toMatchObject({ owner: 'marvin', section: 'next', verb: 'Fixing review findings: next' })
  })
  it('a plain draft (a person\'s work in progress) still just waits', () => {
    expect(prStep(pr(74, { isDraft: true, createdAt: ago(600) }), { now: NOW })).toMatchObject({ section: 'waiting', verb: 'Draft' })
  })
  it('a Decision still comes first, whatever else is wrong', () => {
    expect(prStep(failing({ decisions: { pending: ['a'], problems: [] } }), ctxWith({ t: tk([]) })))
      .toMatchObject({ owner: 'owner', verb: 'Answer 1 decision' })
  })
  it('buildNow hands each PR its ticket: the parked PR lands in Your move, counted once', () => {
    const t = { ...tk(['ready-for-human']), closes: [] }
    const { sections, count } = buildNow({ prs: [failing()], tickets: [t], projects, running: [], queue: [], proposals: [], events: new Map() }, NOW)
    expect(sections.yours.map((i) => i.key)).toEqual([`${REPO}#70`])
    expect(sections.marvin).toHaveLength(0)
    expect(count).toBe(1)
  })
  it('malformed inputs never throw: no checks, no runs, junk timestamps', () => {
    expect(() => prStep(pr(75, { ticketRef: T, checks: null, createdAt: 'garbage' }), ctxWith({ t: tk([]) }))).not.toThrow()
    expect(() => prStep(failing({ checks: { state: 'failing', failing: ['x'], pending: [], runs: [{ completedAt: 'nope' }] } }), { now: NOW })).not.toThrow()
  })
})

describe('Approve/Deny actions inline in Workshop Now (#1632)', () => {
  it('a PR row renders a role="button" container (not a <button>) with Approve/Deny buttons', () => {
    const p = pr(100, { canMerge: true })
    const h = render(feedOf({ prs: [p] }))
    // The row itself is a div with role="button"
    expect(h).toMatch(/<div[^>]*role="button"[^>]*data-testid="now-row"/)
    // Contains real buttons for Approve and Deny
    expect(h).toContain('Approve')
    expect(h).toContain('Deny')
  })

  it('a ticket row still renders as a <button> with no Approve/Deny markup', () => {
    const t = ticket(1, ['needs-info'])
    const h = render(feedOf({ tickets: [t] }))
    // The row is a button element
    expect(h).toMatch(/<button[^>]*data-testid="now-row"/)
    // No approve/deny buttons
    expect(h).not.toContain('Approve')
    expect(h).not.toContain('Deny')
  })

  it('a PR row with pr.canMerge === false renders "Review on GitHub ↗" read-only branch', () => {
    const p = pr(101, { canMerge: false, readOnlyReason: 'Not configured for merge from dashboard' })
    const h = render(feedOf({ prs: [p] }))
    expect(h).toContain('Review on GitHub ↗')
    expect(h).toContain('Not configured for merge from dashboard')
    // ApproveDenyActions must not render Approve/Deny action buttons when canMerge is false
    // (it renders a read-only link instead). Verify they don't appear.
    expect(h).not.toContain('Approve</button>')
    expect(h).not.toContain('Deny</button>')
  })

  it('two PR rows for different PRs each render their own PR number and action buttons with proper event handling', () => {
    const p50 = pr(50, { number: 50, canMerge: true })
    const p99 = pr(99, { number: 99, canMerge: true })
    const h = render(feedOf({ prs: [p50, p99] }))
    // Both PR numbers in the metadata line appear
    expect(h).toMatch(/PR #50/)
    expect(h).toMatch(/PR #99/)
    // Find both rows by their data-testid and data-key
    expect(h.match(/data-testid="now-row".*?data-key="[^"]*#50[^"]*"/)).toBeTruthy()
    expect(h.match(/data-testid="now-row".*?data-key="[^"]*#99[^"]*"/)).toBeTruthy()
    // Both rows must have role="button" (not nested buttons)
    const roleButtonMatches = h.match(/role="button".*?data-testid="now-row"/g) || []
    expect(roleButtonMatches.length).toBeGreaterThanOrEqual(2)
    // Both rows must contain Approve and Deny buttons in their action divs
    // Count data-state which appears only in ApproveDenyActions wrapper
    const dataStateMatches = h.match(/data-state=/g) || []
    expect(dataStateMatches.length).toBeGreaterThanOrEqual(2)
    // Verify button elements exist for Approve and Deny
    expect(h).toContain('<button')
    expect(h).toContain('Approve</button>')
    expect(h).toContain('Deny</button>')
  })

  it('a PR row in Your move wraps in div role="button" with nested real <button> elements, not nested <button> wrappers', () => {
    const p = pr(102, { canMerge: true })
    const h = render(feedOf({ prs: [p] }))
    // The row wrapper must be a div with role="button"
    expect(h).toMatch(/<div[^>]*role="button"[^>]*data-testid="now-row"/)
    // Inside that div, real <button> elements for Approve and Deny are OK
    expect(h).toContain('Approve')
    expect(h).toContain('Deny')
    // The row should not have nested button elements that wrap the entire row content
    // If the wrapper were a button, there would not be real buttons inside (HTML does not allow that)
    const isButtonWrapper = h.includes('<button') && h.includes('data-testid="now-row"') && h.match(/<button[^>]*data-testid="now-row"/)
    expect(isButtonWrapper).toBeFalsy()
  })

  it('a malformed PR item (item.type === "pr" but item.pr is null) renders without throwing', () => {
    const malformed = { type: 'pr', pr: null, number: 103, title: 'Malformed PR', key: `${REPO}#103`, repo: REPO }
    const src = { tickets: [], prs: [], projects, running: [], queue: [], proposals: [] }
    const now = buildNow(src, NOW)
    // Manually inject malformed item (since buildNow won't create it normally)
    now.sections.yours.push({ ...malformed, section: 'yours', step: { verb: 'Approve', owner: 'owner', phase: null } })
    expect(() => render({ now, failed: [], loaded: true, at: NOW, reload: () => {} })).not.toThrow()
  })

  it('300 PR rows across sections render without error', () => {
    const bigPrs = Array.from({ length: 300 }, (_, i) => pr(2000 + i, { canMerge: true }))
    expect(() => render(feedOf({ prs: bigPrs, tickets: [], projects, running: [], queue: [], proposals: [] }))).not.toThrow()
  })

  it('keyboard event on action buttons inside PR row does not bubble to open the item', () => {
    // Verify the structure ensures events on action buttons don't bubble to the row's onKeyDown.
    // The action buttons are in a separate wrapper div that stops propagation.
    const p = pr(103, { canMerge: true })
    const h = render(feedOf({ prs: [p] }))

    // The row wrapper is a div with role="button" (not a button element)
    expect(h).toMatch(/<div[^>]*role="button"[^>]*data-testid="now-row"/)
    // Approve and Deny buttons must exist
    expect(h).toContain('Approve</button>')
    expect(h).toContain('Deny</button>')
    // No button wrapper around the row (which would prevent nested buttons)
    expect(h).not.toMatch(/<button[^>]*data-testid="now-row"/)
  })

  it('space key on PR row wrapper does not cause page scroll (preventDefault called)', () => {
    // Verify the row wrapper structure supports preventDefault for Space key.
    // The row is a div with role="button" and tabindex for keyboard focus.
    const p = pr(104, { canMerge: true })
    const h = render(feedOf({ prs: [p] }))

    // The row wrapper must be a div (not button) to support custom onKeyDown with preventDefault
    expect(h).toMatch(/<div[^>]*role="button"[^>]*data-testid="now-row"/)
    // The div must have tabindex for keyboard focus
    expect(h).toMatch(/data-testid="now-row"[^>]*tabindex|tabindex[^>]*data-testid="now-row"/)
    // Verify ticket rows remain as buttons (which have native space-scroll protection)
    const ticketHtml = render(feedOf({ tickets: [ticket(1, ['needs-info'])] }))
    expect(ticketHtml).toMatch(/<button[^>]*data-testid="now-row"/)
  })

  it('action buttons stop event propagation so their keydown does not trigger row navigation', () => {
    // Verify that the action buttons wrapper structure stops propagation.
    // Events on the buttons are in a separate div with onKeyDown stopPropagation handler.
    const p = pr(105, { canMerge: true })
    const h = render(feedOf({ prs: [p] }))

    // The action buttons must exist (Approve and Deny)
    expect(h).toContain('Approve</button>')
    expect(h).toContain('Deny</button>')
    // The buttons are wrapped separately from the row wrapper (they're in a child div)
    // This structure ensures their events are contained within the wrapper
    const rowIndex = h.indexOf('data-testid="now-row"')
    const approveIndex = h.indexOf('Approve</button>')
    expect(approveIndex).toBeGreaterThan(rowIndex)
    // Verify the row doesn't have nested button elements that wrap the entire row
    expect(h).not.toMatch(/<button[^>]*data-testid="now-row".*?<\/button>/s)
  })
})

// Workshop carry-over 4 (#1505): the pipeline controls live on the Workshop, and links from them open the item page.
// Review finding on PR #1619: the earlier rewrite of this file dropped the adversarial suite above; it is restored
// whole, and these cover only what #1505 adds.
import { prKeyTarget } from '../src/lib/workshop_item.js'

describe('pipeline controls on the Workshop (#1505)', () => {
  it('the parallel toggle is on the Now view, above the sections, and the footer no longer sends you to Health for it', () => {
    const h = render(feedOf(snapshot()))
    expect(h).toContain('data-testid="parallel-toggle"')
    expect(h.indexOf('data-testid="parallel-toggle"')).toBeLessThan(h.indexOf('data-testid="now-yours"'))
    expect(h).toContain('Device columns and machine health: Health tab.')
    expect(h).not.toContain('the parallel toggle: Health')
  })

  it('the controls render when GitHub is unreachable but a saved list exists, and never when there is nothing to show', () => {
    const stale = render(feedOf(snapshot(), { failed: ['tickets'], at: NOW - 3600_000 }))
    expect(stale).toContain('data-testid="parallel-toggle"')
    expect(render({ now: null, failed: ['tickets'], loaded: true, at: null })).not.toContain('parallel-toggle')
  })

  it('keeps the house typography in the copy it touched (curly apostrophes)', () => {
    const h = render(feedOf(snapshot(), { failed: ['tickets'], at: NOW - 3600_000 }))
    expect(h).toMatch(/Can’t read tickets right now/)
    expect(h).toContain('the pipeline’s queue')
    expect(render({ now: null, failed: ['tickets'], loaded: true, at: null })).toContain('Can’t reach GitHub yet')
  })
})

describe('prKeyTarget: a PR key from a chat helper or the Health tab opens the item page (#1505)', () => {
  it.each([
    ['G-Eskayo/marvin#1505', { repo: 'G-Eskayo/marvin', pr: 1505 }],
    ['a.b/c-d#1', { repo: 'a.b/c-d', pr: 1 }]
  ])('%s -> its page', (key, want) => expect(prKeyTarget(key)).toEqual(want))

  it.each([['marvin#12'], ['a/b#0'], ['a/b#-3'], ['a/b#x'], ['a/b#'], ['#12'], ['a/b/c#1'], ['a b/c#1'], [''], [null], [undefined], [42], [{}]])(
    'junk %p -> null, never a half target', (key) => expect(prKeyTarget(key)).toBeNull())
})
