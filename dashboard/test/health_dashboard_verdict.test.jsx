import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { OverallBadge } from '../src/components/HealthDashboard.jsx'

describe('OverallBadge with copy metadata', () => {
  it('shows "No health data yet" for grey status', () => {
    const html = renderToStaticMarkup(<OverallBadge overall="grey" generatedAt={null} refreshing={false} onRefresh={() => {}} copy={{ legacy: true, ageS: null }} />)
    expect(html).toContain('No health data yet')
  })

  it('shows source line for fresh data', () => {
    const copy = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: 120, stale: false, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={copy} />)
    expect(html).toContain('From Mac mini, as of 2 min ago')
  })

  it('shows stale banner with producer-unreachable vs. sweep-not-run distinction', () => {
    const staleCopy = { ageS: 180, stale: true, producerUnreachable: false, hostLabel: null, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={staleCopy} />)
    expect(html).toContain("sweep hasn&#x27;t run")

    const unreachableCopy = { ageS: 180, stale: true, producerUnreachable: true, hostLabel: null, legacy: false }
    const html2 = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={unreachableCopy} />)
    expect(html2).toContain('producer unreachable')
  })

  it('shows stale amber for stale-and-would-read-healthy (green status but stale)', () => {
    const staleCopy = { ageS: 180, stale: true, producerUnreachable: false, hostLabel: null, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={staleCopy} />)
    expect(html).toContain('amber')
  })

  it('handles legacy copy as no-data case', () => {
    const legacyCopy = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: null, stale: true, legacy: true }
    const html = renderToStaticMarkup(<OverallBadge overall="grey" generatedAt={null} refreshing={false} onRefresh={() => {}} copy={legacyCopy} />)
    expect(html).toContain('No health data yet')
  })
})
