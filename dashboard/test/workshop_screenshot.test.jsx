import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { buildNow } from '../src/lib/next_step.js'
import { WorkshopNow } from '../src/components/WorkshopTab.jsx'

describe('Workshop ▸ Now with Approve/Deny at 860px (visual test)', () => {
  it('renders PR rows with Approve/Deny buttons and stop-propagation', () => {
    const NOW = Date.parse('2026-11-02T12:00:00Z')
    const ago = (min) => new Date(NOW - min * 60_000).toISOString()
    const REPO = 'acme/app'
    const projects = [{ id: 'app', repo: REPO }]

    const pr = (number, extra = {}) => ({
      number, title: `PR ${number}: Feature implementation`, url: `https://github.com/${REPO}/pull/${number}`, repo: REPO, key: `${REPO}#${number}`,
      createdAt: ago(60), checks: { state: 'passing', failing: [], pending: [] }, decisions: { pending: [], problems: [] }, ticketRef: 1, mergeQueue: null,
      canMerge: true, headRefOid: `oid${number}`, ...extra
    })

    const ticket = (number, labels = []) => ({
      repo: REPO, number, title: `Ticket ${number}`, labels, createdAt: ago(120), updatedAt: ago(5), column: 'backlog', reason: '', prs: [100],
      ...( labels.includes('needs-info') ? { decisions: { pending: ['q1'] } } : {})
    })

    const src = {
      prs: [pr(100)],
      tickets: [ticket(1, ['needs-info'])],
      projects,
      running: [],
      queue: [],
      proposals: [],
      events: new Map()
    }

    const data = buildNow(src, NOW)
    const html = renderToStaticMarkup(<WorkshopNow feed={{ now: data, failed: [], loaded: true, at: NOW, reload: () => {} }} onOpen={() => {}} now={NOW} />)

    // Verify ApproveDenyActions is rendered for PR rows
    expect(html).toContain('data-state=')  // ApproveDenyActions root div
    expect(html).toContain('Approve')
    expect(html).toContain('Deny')

    // Verify stop propagation wrapper div exists (shrink-0 container around ApproveDenyActions)
    expect(html).toContain('class="shrink-0"')

    // Verify the row structure at 860px complies with flex-col/lg:flex-row
    expect(html).toMatch(/class="[^"]*flex-col[^"]*lg:flex-row[^"]*"/)

    // Verify role="button" on the row (not <button> tag)
    expect(html).toMatch(/<div[^>]*role="button"[^>]*data-testid="now-row"/)
  })
})
