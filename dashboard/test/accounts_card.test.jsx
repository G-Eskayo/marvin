import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { AccountsCard } from '../src/components/AccountsCard.jsx'

const NOW = Date.parse('2026-10-30T12:00:00Z')
const r = (id, machine, state, extra = {}) => ({ id, machine, state, label: id, blocks: 'b', renew: { how: 'tab', command: 'x' }, ...extra })

describe('AccountsCard', () => {
  it('renders machine headings and account rows', () => {
    const rows = [r('github', 'mini', 'works'), r('claude', 'mini', 'failed', { detail: 'no login' })]
    const html = renderToStaticMarkup(<AccountsCard rows={rows} thisMachine="mini" now={NOW} />)
    expect(html).toContain('mini')
    expect(html).toContain('github')
    expect(html).toContain('claude')
  })
  it('uses effectiveState for the dot color and word', () => {
    const rows = [r('a', 'm', 'works', { live: false, verified_at: NOW })]
    const html = renderToStaticMarkup(<AccountsCard rows={rows} now={NOW} />)
    expect(html).toContain('data-severity="unmonitored"')
    expect(html).toContain("Couldn&#x27;t check")
  })
  it('appends staleness detail when demoted by age', () => {
    const rows = [r('a', 'm', 'works', { verified_at: '2026-10-30T11:20:00Z', live: true })]
    const html = renderToStaticMarkup(<AccountsCard rows={rows} now={NOW} />)
    expect(html).toContain('last confirmed')
  })
  it('folds not_needed rows into the hidden count', () => {
    const rows = [
      r('a', 'm', 'works'),
      r('b', 'm', 'not_needed'),
      r('c', 'm', 'not_needed')
    ]
    const html = renderToStaticMarkup(<AccountsCard rows={rows} now={NOW} />)
    expect(html).toContain('2 more not needed')
  })
})
