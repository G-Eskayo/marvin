import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { OverallBadge } from '../src/components/HealthDashboard.jsx'

const mockRefresh = vi.fn()

describe('OverallBadge (tests 13-19)', () => {
  it('test 13: overall grey with legacy/no ageS renders No health data yet', () => {
    const html = renderToStaticMarkup(<OverallBadge overall="grey" copy={{ legacy: true, ageS: null }} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(html).toContain('No health data yet')
  })

  it('test 14: fresh stamped copy source line reads From hostLabel, as of ago', () => {
    const copy = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: 60, stale: false, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" copy={copy} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(html).toMatch(/From Mac mini, as of/)
  })

  it('test 15: overall red/yellow with ageS renders severity text, not No health data yet', () => {
    const copy = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: 60, stale: false, legacy: false }
    const redHtml = renderToStaticMarkup(<OverallBadge overall="red" copy={copy} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(redHtml).toContain('Something is broken')
    expect(redHtml).not.toContain('No health data yet')

    const yellowHtml = renderToStaticMarkup(<OverallBadge overall="yellow" copy={copy} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(yellowHtml).toContain('Degraded')
    expect(yellowHtml).not.toContain('No health data yet')
  })

  it('test 16: stale badge with green overall uses amber colors, not emerald', () => {
    const copy = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: 60, stale: true, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" copy={copy} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(html).toContain('bg-amber-950')
    expect(html).toContain('border-amber-900')
    expect(html).not.toContain('emerald')
  })

  it('test 17: stale banner shows reason producerUnreachable vs sweep not run', () => {
    const copyUnreachable = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: 60, stale: true, producerUnreachable: true }
    const unreachableHtml = renderToStaticMarkup(<OverallBadge overall="yellow" copy={copyUnreachable} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(unreachableHtml).toContain('producer unreachable')

    const copySweepNotRun = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: 60, stale: true, producerUnreachable: false }
    const sweepHtml = renderToStaticMarkup(<OverallBadge overall="yellow" copy={copySweepNotRun} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(sweepHtml).toContain('sweep hasn')
    expect(sweepHtml).toContain('t run')
  })

  it('test 18: null/undefined/NaN ageS renders without error', () => {
    const testCases = [null, undefined, { ageS: NaN }, { ageS: null }]
    for (const copy of testCases) {
      expect(() => renderToStaticMarkup(
        <OverallBadge overall="grey" copy={copy} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />
      )).not.toThrow()
    }
  })

  it('test 19: source-line element has no truncate/line-clamp/overflow-hidden class', () => {
    const copy = { host: 'mac-mini-1', hostLabel: 'Very Long Name That Would Normally Truncate', ageS: 60, stale: false, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" copy={copy} generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={mockRefresh} />)
    expect(html).toMatch(/From Very Long Name/)
    expect(html).not.toContain('truncate')
    expect(html).not.toContain('line-clamp')
    expect(html).not.toContain('overflow-hidden')
  })
})
