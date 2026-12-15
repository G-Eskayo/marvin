import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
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
    expect(html).toContain('sweep hasn&#x27;t run')

    const unreachableCopy = { ageS: 180, stale: true, producerUnreachable: true, hostLabel: null, legacy: false }
    const html2 = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={unreachableCopy} />)
    expect(html2).toContain('producer unreachable')
  })

  it('shows stale amber for stale-and-would-read-healthy (green status but stale)', () => {
    const staleCopy = { ageS: 180, stale: true, producerUnreachable: false, hostLabel: null, legacy: false }
    const html = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={staleCopy} />)
    // The badge's own colours (its dot and border), not the stale banner's bg-amber-950, which shows for any stale copy
    expect(html).toContain('bg-amber-500')
    expect(html).toContain('border-amber-900')
    expect(html).not.toContain('bg-emerald')
    const fresh = renderToStaticMarkup(<OverallBadge overall="green" generatedAt="2026-11-10T12:00:00Z" refreshing={false} onRefresh={() => {}} copy={{ ...staleCopy, stale: false }} />)
    expect(fresh).not.toContain('bg-amber-500')
  })

  it('a red verdict from a stamped copy with no age still says "Something is broken", never "No health data yet"', () => {
    const noAge = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: null, stale: false, legacy: false }
    for (const [overall, words] of [['red', 'Something is broken'], ['yellow', 'Degraded']]) {
      const html = renderToStaticMarkup(<OverallBadge overall={overall} generatedAt={null} refreshing={false} onRefresh={() => {}} copy={noAge} />)
      expect(html).toContain(words)
      expect(html).not.toContain('No health data yet')
    }
  })

  it('handles legacy copy as no-data case', () => {
    const legacyCopy = { host: 'mac-mini-1', hostLabel: 'Mac mini', ageS: null, stale: true, legacy: true }
    const html = renderToStaticMarkup(<OverallBadge overall="grey" generatedAt={null} refreshing={false} onRefresh={() => {}} copy={legacyCopy} />)
    expect(html).toContain('No health data yet')
  })
})

describe('Health page wiring after merging main (#1260 with DeviceColumns, prKeyTarget)', () => {
  const read = (rel) => readFileSync(path.resolve(import.meta.dirname, rel), 'utf8')

  it('the overview passes the stamped copy to the badge and still shows the device columns', () => {
    const src = read('../src/components/HealthDashboard.jsx')
    expect(src).toMatch(/<OverallBadge [^>]*copy=\{status\.copy\}/)
    expect(src).toMatch(/<DeviceColumns \/>/)
    expect(src).toMatch(/^import DeviceColumns from '\.\/DeviceColumns\.jsx'$/m)
  })

  it('App keeps both the verdict age (tab dot) and the PR-key parser (cross-tab links)', () => {
    const app = read('../src/App.jsx')
    expect(app).toMatch(/^import \{ verdictAge \} from '\.\/lib\/vitals_verdict\.js'$/m)
    expect(app).toMatch(/^import \{ prKeyTarget \} from '\.\/lib\/workshop_item\.js'$/m)
    expect(app).toMatch(/verdictAge\(health\.copy\)/)
    expect(app).toMatch(/prKeyTarget\(prKey\)/)
  })
})
