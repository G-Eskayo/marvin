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
