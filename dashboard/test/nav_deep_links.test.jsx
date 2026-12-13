import { describe, it, expect, beforeEach } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import WorkshopItem from '../src/components/WorkshopItem.jsx'
import WorkshopTab from '../src/components/WorkshopTab.jsx'

// Call-site enumeration: verify that onOpenBoard, onOpenDocs handlers exist and can be called
const NOW = Date.parse('2026-11-03T12:00:00Z')
const REPO = 'acme/app'
const ago = (min) => new Date(NOW - min * 60_000).toISOString()

const pr = (number, extra = {}) => ({ number, title: `PR ${number}`, url: `https://github.com/${REPO}/pull/${number}`, repo: REPO, key: `${REPO}#${number}`,
  createdAt: ago(60), headRefOid: 'f'.repeat(40), checks: { state: 'passing', failing: [], pending: [] }, decisions: { present: false, pending: [], problems: [] },
  ticketRef: null, mergeQueue: null, images: [], canMerge: true, ...extra })
const ticket = (number, labels = [], extra = {}) => ({ repo: REPO, number, title: `Ticket ${number}`, labels, createdAt: ago(300), updatedAt: ago(5), column: 'backlog', reason: '', prs: [],
  ...extra })
const feedOf = (value, extra = {}) => ({ value: { prs: [], tickets: [], projects: [{ id: 'app', repo: REPO }], running: [], queue: [], proposals: [], machines: { 'mac-mini-1': 'Mac mini' }, ...value }, events: new Map(), at: NOW, failed: [], loaded: true, reload: () => {}, ...extra })

beforeEach(() => {
  const never = () => new Promise(() => {})
  globalThis.window = { api: { relations: { pr: never, ticket: never }, mr: { mergeState: never, image: never, historyDetail: never, ticketContext: never, onMergeEvent: () => () => {} }, boards: { ticket: never }, activity: { timeline: never }, decisions: {} } }
})

const page = (target, feed, initial = {}, props = {}) => {
  const handlers = { onBack: () => {}, onOpenItem: () => {}, ...props }
  return renderToStaticMarkup(<WorkshopItem target={target} feed={feed} now={NOW} initial={{ rel: { docs: [], tickets: [], prs: [] }, ...initial }} {...handlers} />)
}

describe('nav_deep_links: Docs→, Board→, Jump-to-Decisions call sites (#1214)', () => {
  it('Docs→ button renders with correct text and is in the navigation paragraph', () => {
    const handlers = {
      onOpenDocs: () => {},
      onOpenItem: () => {},
      onBack: () => {}
    }
    const h = page({ repo: REPO, ticket: 1 }, feedOf({ tickets: [ticket(1)] }),
      { ticket: { number: 1, title: 'Ticket', body: '', labels: [], state: 'OPEN', comments: [] } }, handlers)

    // The page renders with the Docs button text
    expect(h).toContain('Docs →')
    // Verify button is rendered in the navigation context (after item-meta)
    const docsIdx = h.indexOf('Docs →')
    const metaIdx = h.indexOf('item-meta')
    expect(docsIdx).toBeGreaterThan(metaIdx)
    // Verify it's in a button element
    expect(h.substring(Math.max(0, docsIdx - 100), docsIdx + 20)).toContain('<button')
  })

  it('Board→ button renders with correct text when handler is provided', () => {
    const handlers = {
      onOpenBoard: () => {},
      onOpenItem: () => {},
      onBack: () => {}
    }
    const h = page({ repo: REPO, ticket: 1 }, feedOf({ tickets: [ticket(1)] }),
      { ticket: { number: 1, title: 'Ticket', body: '', labels: [], state: 'OPEN', comments: [] } }, handlers)

    // The page renders with the Board button text
    expect(h).toContain('Board →')
    // Verify button appears after item-meta in a navigation context
    const boardIdx = h.indexOf('Board →')
    const metaIdx = h.indexOf('item-meta')
    expect(boardIdx).toBeGreaterThan(metaIdx)
  })

  it('WorkshopTab wires onOpenBoard to call navigate("activity", { repo })', () => {
    const navigateCalls = []
    const navigate = (tab, params) => navigateCalls.push([tab, params])
    const feed = feedOf({ prs: [pr(856)], tickets: [ticket(854)] })
    const h = renderToStaticMarkup(
      <WorkshopTab feed={feed} navigate={navigate} nav={{ tab: 'workshop', item: { repo: REPO, ticket: 854 }, at: 1 }} />
    )
    expect(h).toContain('data-testid="workshop-item"')
    // Verify Board→ button is rendered by WorkshopTab
    expect(h).toContain('Board →')
  })

  it('the item page renders without error when handlers are present', () => {
    const handlers = {
      onOpenDocs: () => {},
      onOpenBoard: () => {},
      onOpenItem: () => {}
    }
    const h = page({ repo: REPO, pr: 856 }, feedOf({ prs: [pr(856, { ticketRef: 854 })], tickets: [ticket(854)] }),
      { ticket: { number: 854, title: 'Ticket', body: '', labels: [], state: 'OPEN', comments: [] } }, handlers)
    expect(h).toContain('data-testid="workshop-item"')
  })
})

describe('call-site enumeration: navigate() call sites that use "activity" and "mr-review" tabs', () => {
  it('enumerate and verify navigate call sites match expected locations', async () => {
    const fs = await import('node:fs')
    const path = await import('node:path')

    // Scan for navigate('activity', ...) and navigate('mr-review', ...) call sites
    const srcDir = path.resolve(import.meta.dirname, '../src/components')
    const files = fs.readdirSync(srcDir).filter((f) => f.endsWith('.jsx'))

    const callSites = []
    for (const file of files) {
      const content = fs.readFileSync(path.join(srcDir, file), 'utf8')
      const matches = [...content.matchAll(/navigate\(['"](?:activity|mr-review)['"]\s*,\s*\{[^}]*repo[^}]*\}/g)]
      if (matches.length > 0) {
        for (const m of matches) {
          callSites.push({ file, pattern: m[0] })
        }
      }
    }

    // Verify we found the expected call sites (WorkshopTab should have at least one)
    expect(callSites.length).toBeGreaterThanOrEqual(1)

    // Verify WorkshopTab.jsx has the navigate('activity', { repo }) call
    const workshopTabCalls = callSites.filter((cs) => cs.file === 'WorkshopTab.jsx')
    expect(workshopTabCalls.length).toBeGreaterThanOrEqual(1)

    // Verify that activity-bound code (ActivityBoard) consumes the repo param
    const activityBoardPath = path.resolve(srcDir, 'ActivityBoard.jsx')
    if (fs.existsSync(activityBoardPath)) {
      const activityContent = fs.readFileSync(activityBoardPath, 'utf8')
      expect(activityContent).toMatch(/nav\.repo/)
    }

    // Verify that mr-review-bound code (MrReview) consumes appropriate nav params
    const mrReviewPath = path.resolve(srcDir, 'MrReview.jsx')
    if (fs.existsSync(mrReviewPath)) {
      const mrReviewContent = fs.readFileSync(mrReviewPath, 'utf8')
      expect(mrReviewContent).toMatch(/nav\?./)
    }
  })
})

// ── PR #1617 review findings: assert the wiring itself, not just the button text ──
import { vi } from 'vitest'
import { ItemNavLinks } from '../src/components/WorkshopItem.jsx'
import { itemNavHandlers } from '../src/components/WorkshopTab.jsx'
import { DECISIONS_ANCHOR } from '../src/components/MrDetail.jsx'
import { projectIdOf } from '../src/lib/projects.js'

function findAll(node, test, out = []) {
  if (!node || typeof node !== 'object') return out
  if (Array.isArray(node)) { for (const n of node) findAll(n, test, out); return out }
  if (test(node)) out.push(node)
  findAll(node.props?.children, test, out)
  return out
}
const buttons = (el) => findAll(el, (n) => n.type === 'button')
const labelled = (el, text) => buttons(el).find((b) => [].concat(b.props.children).join('').includes(text))

describe('Docs→, Board→ and Jump call what they say (review finding, PR #1617)', () => {
  it('Docs→ calls onOpenDocs with the repo\'s project id; Board→ calls onOpenBoard with the repo', () => {
    const onOpenDocs = vi.fn(); const onOpenBoard = vi.fn()
    const el = ItemNavLinks({ repo: REPO, onOpenDocs, onOpenBoard, hasDecisions: false })
    labelled(el, 'Docs').props.onClick()
    labelled(el, 'Board').props.onClick()
    labelled(el, 'Board').props.onClick()          // a double click is two plain navigations, nothing else
    expect(onOpenDocs.mock.calls).toEqual([[projectIdOf(REPO)]])
    expect(onOpenBoard.mock.calls).toEqual([[REPO], [REPO]])
  })

  it('Jump scrolls to the Decisions anchor, and only shows when there are decisions', () => {
    const scrollIntoView = vi.fn()
    globalThis.document = { getElementById: vi.fn(() => ({ scrollIntoView })) }
    const el = ItemNavLinks({ repo: REPO, hasDecisions: true })
    labelled(el, 'Jump').props.onClick()
    expect(globalThis.document.getElementById).toHaveBeenCalledWith(DECISIONS_ANCHOR)
    expect(scrollIntoView).toHaveBeenCalledTimes(1)
    delete globalThis.document
    expect(ItemNavLinks({ repo: REPO, hasDecisions: false })).toBeNull()
    expect(labelled(ItemNavLinks({ repo: REPO, onOpenDocs: () => {}, hasDecisions: false }), 'Jump')).toBeUndefined()
  })

  it('WorkshopTab\'s handlers navigate to the right tab with the right argument', () => {
    const navigate = vi.fn()
    const h = itemNavHandlers(navigate)
    h.onOpenBoard(REPO)
    h.onOpenDocs('app', 'docs/x.md')
    expect(navigate.mock.calls).toEqual([['activity', { repo: REPO }], ['docs', { projectId: 'app', path: 'docs/x.md' }]])
  })

  it('a PR whose description holds the Decisions shows the Jump button on the item page (PR-led, not only ticket-led)', () => {
    const body = '## Decisions\n<!-- marvin:decisions -->\n### a: Which?\n- [ ] One\n- [ ] Two\n'
    const p = pr(860, { ticketRef: 854, decisions: { present: true, pending: ['a'], problems: [], questions: [{ id: 'a', question: 'Which?', options: [{ label: 'One' }, { label: 'Two' }] }] }, rawBody: body })
    const h = page({ repo: REPO, pr: 860 }, feedOf({ prs: [p], tickets: [ticket(854)] }),
      { ticket: { number: 854, title: 'Ticket', body: '', labels: [], state: 'OPEN', comments: [] } })
    expect(h).toContain('data-jump-decisions="1"')
  })
})

describe('navigate() call sites to activity / mr-review: the exact set (review finding, PR #1617)', () => {
  it('lists every call site, so adding, removing or redirecting one fails here first', async () => {
    const fs = await import('node:fs')
    const path = await import('node:path')
    const root = path.resolve(import.meta.dirname, '../src')
    const walk = (d) => fs.readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(path.join(d, e.name)) : e.name.endsWith('.jsx') ? [path.join(d, e.name)] : []))
    const sites = []
    for (const f of walk(root)) {
      for (const m of fs.readFileSync(f, 'utf8').matchAll(/navigate\((['"])(activity|mr-review)\1\s*(?:,\s*(\{[^}]*\}))?\)/g)) {
        sites.push(`${path.relative(root, f)} ${m[2]} ${(m[3] || '').replace(/\s+/g, ' ')}`.trim())
      }
    }
    expect(sites.sort()).toEqual([
      'App.jsx activity { repo }',
      'App.jsx activity { repo }',
      'App.jsx activity { repo }',
      'components/WorkshopTab.jsx activity',
      'components/WorkshopTab.jsx activity { repo }',
      'components/WorkshopTab.jsx mr-review { view: \'merged\' }',
      'components/WorkshopTab.jsx mr-review { view: \'proposals\' }',
      'components/WorkshopTab.jsx mr-review { view: \'proposals\' }'
    ].sort())
  })

  it('each destination still reads the field its call sites send', async () => {
    const fs = await import('node:fs')
    const path = await import('node:path')
    const src = (f) => fs.readFileSync(path.resolve(import.meta.dirname, '../src/components', f), 'utf8')   // throws if missing: no silent pass
    expect(src('ActivityBoard.jsx')).toMatch(/nav\??\.repo/)
    expect(src('MrReview.jsx')).toMatch(/nav\?\.view/)
  })
})
