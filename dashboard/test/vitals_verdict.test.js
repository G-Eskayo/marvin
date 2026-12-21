import { describe, it, expect } from 'vitest'
import { verdictAge, sourceLineCopy, staleBannerCopy, noDataLineCopy } from '../src/lib/vitals_verdict.js'

describe('vitals_verdict verdict builders', () => {
  it('formats age in readable labels', () => {
    expect(verdictAge({ ageS: 30 })).toBe('just now')
    expect(verdictAge({ ageS: 120 })).toBe('2 min ago')
    expect(verdictAge({ ageS: 3600 })).toBe('1 h ago')
    expect(verdictAge({ ageS: 7200 })).toBe('2 h ago')
    expect(verdictAge({ ageS: 86400 })).toBe('24 h ago')
    expect(verdictAge({ ageS: 172800 })).toBe('2 days ago')
    expect(verdictAge({ ageS: null })).toBe(null)
    expect(verdictAge(null)).toBe(null)
  })

  it('builds source lines showing Mac and age', () => {
    const c = { ageS: 120, hostLabel: 'Mac mini', host: 'mac-mini-1', stale: false, legacy: false }
    expect(sourceLineCopy(c)).toBe('From Mac mini, as of 2 min ago')

    const legacy = { ...c, legacy: true }
    expect(sourceLineCopy(legacy)).toBe(null)

    const unreachable = { ...c, producerUnreachable: true }
    expect(sourceLineCopy(unreachable)).toBe(null)

    const unknown = { ageS: 60, hostLabel: null, host: null, stale: false, legacy: false }
    expect(sourceLineCopy(unknown)).toBe('From unknown, as of 1 min ago')
  })

  it('builds stale banners with producer-unreachable vs. sweep-not-run distinctions', () => {
    const c = { ageS: 180, stale: true, producerUnreachable: false }
    const banner = staleBannerCopy(c)
    expect(banner).toEqual({ text: "verdict is 3 min ago · sweep hasn't run", level: 'amber' })

    const unreachable = { ageS: 180, stale: true, producerUnreachable: true }
    const unreachedBanner = staleBannerCopy(unreachable)
    expect(unreachedBanner).toEqual({ text: 'verdict is 3 min ago · producer unreachable', level: 'amber' })

    expect(staleBannerCopy({ ageS: 60, stale: false })).toBe(null)
    expect(staleBannerCopy(null)).toBe(null)
  })

  it('builds no-data lines for missing/legacy/unreachable states', () => {
    expect(noDataLineCopy({ legacy: true, ageS: null })).toBe('legacy (untrusted)')
    expect(noDataLineCopy({ legacy: false, ageS: null, producerUnreachable: true })).toBe('producer unreachable')
    expect(noDataLineCopy({ legacy: false, ageS: 120, producerUnreachable: false })).toBe(null)
    expect(noDataLineCopy(null)).toBe(null)
  })
})
