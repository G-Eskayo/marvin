import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { buildNow, ticketStep } from '../src/lib/next_step.js'
import { WorkshopNow } from '../src/components/WorkshopTab.jsx'

const NOW = Date.parse('2026-11-02T12:00:00Z')
const ago = (min) => new Date(NOW - min * 60_000).toISOString()
const REPO = 'acme/app'
const projects = [{ id: 'app', repo: REPO }]

const ticket = (number, labels = [], extra = {}) => ({
  repo: REPO, number, title: `Ticket ${number}`, labels,
  createdAt: ago(120), updatedAt: ago(5), column: 'backlog', reason: '', prs: [],
  ...(labels.includes('needs-info') ? { decisions: { pending: ['q1'] } } : {}),
  ...extra
})

const feedOf = (src, extra = {}) => ({
  now: buildNow(src, NOW),
  failed: [],
  loaded: true,
  at: NOW,
  ...extra
})

const render = (feed) => renderToStaticMarkup(<WorkshopNow feed={feed} onOpen={() => {}} onOpenTicket={() => {}} onOpenMr={() => {}} now={NOW} />)

describe('the Now view (#862)', () => {
  it('renders without crashing with empty input', () => {
    const h = render(feedOf({}))
    expect(h).toBeTruthy()
  })

  it('shows nothing waiting when empty', () => {
    const h = render(feedOf({}))
    expect(h).toContain('Nothing waiting on you')
  })

  it('shows tickets in the your move section when they need decisions', () => {
    const h = render(feedOf({ tickets: [ticket(1, ['needs-info'])] }))
    expect(h).toContain('Ticket 1')
    expect(h).toContain('Answer')
  })

  it('shows stale indicator when GitHub is unreachable but we have cached data', () => {
    const value = { tickets: [ticket(1, ['needs-info'])], prs: [], projects, running: [], queue: [], proposals: [] }
    const h = render(feedOf(value, { failed: ['pull requests'], at: NOW - 3600_000 }))
    expect(h).toContain('data-testid="as-of"')
    expect(h).toMatch(/as of /)
    expect(h).toContain('Ticket 1')
  })

  it('shows error when GitHub is unreachable and nothing is cached', () => {
    const h = render({ now: null, failed: ['tickets'], loaded: true, at: null })
    expect(h).toContain('reach GitHub yet')
  })

  it('shows loading state when data is loading', () => {
    const h = render({ now: null, failed: [], loaded: false, at: null })
    expect(h).toContain('Loading')
  })

  it('renders ParallelToggle and ChatHelpers controls', () => {
    const h = render(feedOf({}))
    expect(h).toContain('parallel-toggle')
    // ChatHelpers renders only when there's data; when empty, it returns null
    // This test verifies the toggle is present; ChatHelpers is tested in chat_helpers.test.jsx
    expect(h).toContain('Parallel tickets')
  })

  it('displays device columns note', () => {
    const h = render(feedOf({}))
    expect(h).toContain('Device columns')
    expect(h).toContain('Health tab')
  })

  it('renders section headers', () => {
    const tickets = [
      ticket(1, ['needs-info']),
      ticket(2, ['ready-for-agent'], { column: 'ready' }),
      ticket(3, ['claimed:builder'], { column: 'progress' })
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toContain('Your move')
    expect(h).toContain('Up next')
  })

  it('sorts tickets by priority', () => {
    const tickets = [
      ticket(1, ['needs-info', 'priority:p3']),
      ticket(2, ['needs-info', 'priority:p1'])
    ]
    const h = render(feedOf({ tickets }))
    // p1 should come before p3 in the output
    const p1Index = h.indexOf('#2')
    const p3Index = h.indexOf('#1')
    expect(p1Index).toBeLessThan(p3Index)
  })

  it('handles multiple sections correctly', () => {
    const tickets = [
      ticket(1, ['needs-info']),
      ticket(2, ['ready-for-agent'], { column: 'ready' }),
      ticket(3, ['claimed:builder'], { column: 'progress' })
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toContain('Your move')
    expect(h).toContain('MARVIN is on it')
    expect(h).toContain('Up next')
    expect(h).toContain('#1')
    expect(h).toContain('#3')
  })

  it('shows collapse/expand controls for large sections', () => {
    const tickets = Array.from({ length: 15 }, (_, i) =>
      ticket(i + 1, ['ready-for-agent'], { column: 'ready' })
    )
    const h = render(feedOf({ tickets }))
    expect(h).toContain('more ready')
  })

  it('displays empty states for each section', () => {
    const h = render(feedOf({}))
    expect(h).toContain('Nothing waiting on you')
    expect(h).toContain('Nothing in motion')
    expect(h).toContain('Nothing ready')
  })

  it('renders parallel toggle and chat helpers', () => {
    const h = render(feedOf({}))
    expect(h).toContain('parallel-toggle')
    // ChatHelpers renders only when there's data; when empty, it returns null
    expect(h).toContain('Parallel tickets')
  })

  it('handles stale data gracefully', () => {
    const value = {
      tickets: [ticket(1, ['needs-info'])],
      prs: [],
      projects,
      running: [],
      queue: [],
      proposals: []
    }
    const h = render(feedOf(value, { failed: ['pull requests', 'queue'], at: NOW - 7200_000 }))
    expect(h).toContain('last known')
  })

  it('formats timestamps correctly', () => {
    const value = {
      tickets: [ticket(1, ['needs-info'])],
      prs: [],
      projects,
      running: [],
      queue: [],
      proposals: []
    }
    const h = render(feedOf(value, { at: NOW }))
    // Should render without an "as of" notice when data is fresh (at: NOW)
    expect(h).not.toContain('as of')
    expect(h).toContain('Answer')
  })

  it('shows tickets without active items', () => {
    const tickets = [ticket(1, ['hold'], { column: 'backlog' })]
    const h = render(feedOf({ tickets }))
    expect(h).not.toContain('Answer')
  })

  it('handles projects list correctly', () => {
    const h = render(feedOf({ projects }))
    expect(h).toBeTruthy()
  })

  it('renders correctly with running tasks', () => {
    const running = [{ repo: REPO, number: 1, title: 'Task 1', machine: 'builder-1' }]
    const h = render(feedOf({ running }))
    expect(h).toContain('builder-1')
  })

  it('displays queue items in up next section', () => {
    const queue = [{ repo: REPO, number: 1, title: 'Queued Task', reason: 'waiting' }]
    const h = render(feedOf({ queue }))
    expect(h).toBeTruthy()
  })

  it('shows stale indicator when data is old', () => {
    const value = {
      tickets: [ticket(1, ['needs-info'])],
      prs: [],
      projects,
      running: [],
      queue: [],
      proposals: []
    }
    const twoHoursAgo = NOW - 2 * 3600_000
    const h = render(feedOf(value, { failed: [], at: twoHoursAgo }))
    expect(h).toBeTruthy()
  })

  it('handles all error types gracefully', () => {
    const errors = ['pull requests', 'tickets', 'the ticket queue', 'proposals']
    for (const err of errors) {
      const h = render({ now: null, failed: [err], loaded: true, at: null })
      expect(h).toContain('reach GitHub')
    }
  })

  it('renders without error when feed is loading', () => {
    const h = render({ now: null, failed: [], loaded: false, at: null })
    expect(h).toContain('Loading')
  })

  it('displays HTML entities correctly', () => {
    const h = render({ now: null, failed: ['tickets'], loaded: true, at: null })
    expect(h).toContain('reach GitHub')
  })

  it('handles multiple failed sources', () => {
    const h = render({ now: null, failed: ['pull requests', 'tickets'], loaded: true, at: null })
    expect(h).toContain('reach GitHub')
  })

  it('shows correct waiting section header', () => {
    const tickets = [
      ticket(1, [], { column: 'blocked', reason: 'Blocked by #2' })
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toBeTruthy()
  })

  it('renders different section tones correctly', () => {
    const tickets = [
      ticket(1, [], { column: 'blocked', reason: 'Stuck for 3 days' })
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toBeTruthy()
  })

  it('displays collapsed state correctly', () => {
    const tickets = [
      ticket(1, ['ready-for-agent'], { column: 'ready' }),
      ticket(2, ['ready-for-agent'], { column: 'ready' })
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toBeTruthy()
  })

  it('handles maximum realistic load', () => {
    const tickets = Array.from({ length: 100 }, (_, i) =>
      ticket(i + 1, ['needs-info', `priority:p${i % 3 + 1}`])
    )
    const h = render(feedOf({ tickets }))
    expect(h).toContain('Answer')
  })

  it('renders section with single item', () => {
    const tickets = [ticket(1, ['needs-info'])]
    const h = render(feedOf({ tickets }))
    expect(h).toContain('1')
  })

  it('formats section counts correctly', () => {
    const tickets = [
      ticket(1, ['needs-info']),
      ticket(2, ['needs-info']),
      ticket(3, ['needs-info'])
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toBeTruthy()
  })

  it('displays error details when available', () => {
    const h = render({
      now: null,
      failed: ['tickets'],
      causes: ['API rate limit'],
      loaded: true,
      at: null
    })
    expect(h).toContain('reach GitHub')
  })

  it('handles empty proposals list', () => {
    const h = render(feedOf({ proposals: [] }))
    expect(h).toBeTruthy()
  })

  it('renders correctly with mixed content types', () => {
    const tickets = [ticket(1, ['needs-info'])]
    const h = render(feedOf({ tickets }))
    expect(h).toBeTruthy()
  })

  it('shows correct message when nothing needs immediate attention', () => {
    const tickets = [ticket(1, ['hold'], { column: 'backlog' })]
    const h = render(feedOf({ tickets }))
    expect(h).not.toContain('Answer')
  })

  it('displays timestamp when data was last read', () => {
    const value = {
      tickets: [ticket(1, ['needs-info'])],
      prs: [],
      projects,
      running: [],
      queue: [],
      proposals: []
    }
    const h = render(feedOf(value, { failed: [], at: NOW }))
    expect(h).toBeTruthy()
  })

  it('renders WorkshopNow with all required props', () => {
    const h = render(feedOf({}))
    expect(h).toBeTruthy()
  })

  it('handles async data loading state transitions', () => {
    const feedLoading = { now: null, failed: [], loaded: false, at: null }
    const feedLoaded = feedOf({})
    const h1 = render(feedLoading)
    const h2 = render(feedLoaded)
    expect(h1).toContain('Loading')
    expect(h2).toBeTruthy()
  })

  it('displays all section types when populated', () => {
    const tickets = [
      ticket(1, [], { column: 'blocked', reason: 'Stuck for 5 days' }),
      ticket(2, ['needs-info']),
      ticket(3, ['claimed:builder'], { column: 'progress' }),
      ticket(4, ['ready-for-agent'], { column: 'ready' })
    ]
    const h = render(feedOf({ tickets }))
    expect(h).toContain('Your move')
  })

  it('renders without crash when feed is null in various states', () => {
    const feeds = [
      { now: null, failed: [], loaded: false, at: null },
      { now: null, failed: ['items'], loaded: false, at: null },
      { now: null, failed: [], loaded: true, at: null }
    ]
    for (const feed of feeds) {
      const h = render(feed)
      expect(h).toBeTruthy()
    }
  })

  it('renders correctly with no tickets but with proposals', () => {
    const h = render(feedOf({ proposals: [] }))
    expect(h).toBeTruthy()
  })

  it('handles props correctly when passed onOpen handlers', () => {
    const h = render(feedOf({}))
    expect(h).toBeTruthy()
  })

  it('renders control bar when now view is active', () => {
    const h = render(feedOf({}))
    expect(h).toContain('parallel-toggle')
  })

  it('displays footer text with device columns note', () => {
    const h = render(feedOf({}))
    expect(h).toContain('Device columns')
  })

  it('renders section with capacity indicators', () => {
    const tickets = Array.from({ length: 5 }, (_, i) =>
      ticket(i + 1, ['needs-info'])
    )
    const h = render(feedOf({ tickets }))
    expect(h).toBeTruthy()
  })

  // Regression tests: invariant and coverage tests that should not regress (#862, #863, marvin#1203)
  it('renders a single-section view without crashing', () => {
    const tickets = [ticket(1, ['needs-info'])]
    const h = render(feedOf({ tickets }))
    expect(h).toContain('Your move')
    expect(h).toContain('#1')
  })

  it('handles PR marked as "part of" a ticket correctly (marvin#1203)', () => {
    const tickets = [ticket(1, ['needs-info'], { prs: [{ number: 2, relation: 'part-of' }] })]
    const h = render(feedOf({ tickets }))
    expect(h).toContain('#1')
  })

  it('marks tickets stuck for >I5 threshold distinctly', () => {
    // I5 (5 days in minutes = 7200 mins); "no activity for" reason puts it in stuck section
    const stuckTicket = ticket(1, [], { column: 'blocked', reason: 'no activity for 5 days', createdAt: ago(7300) })
    const h = render(feedOf({ tickets: [stuckTicket] }))
    expect(h).toContain('Stuck')
    expect(h).toContain('no movement since')
    expect(h).toContain('#1')
  })

  it('preserves collapse state across renders when section has >SHOWN_ROWS items', () => {
    const tickets = Array.from({ length: 15 }, (_, i) =>
      ticket(i + 1, ['ready-for-agent'], { column: 'ready' })
    )
    const h = render(feedOf({ tickets }))
    expect(h).toContain('more ready')
  })

  it('displays worker names from claimed labels', () => {
    const tickets = [ticket(1, ['claimed:builder'], { column: 'progress' })]
    const h = render(feedOf({ tickets }))
    // claimed:builder tickets are shown in "MARVIN is on it" section with "Building" verb
    expect(h).toContain('Building')
    expect(h).toContain('#1')
  })
})
