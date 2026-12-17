import { describe, it, expect } from 'vitest'
import { verdictAge, sourceLineCopy, staleBannerCopy, noDataLineCopy } from '../src/lib/vitals_verdict.js'

describe('vitals_verdict', () => {
  describe('verdictAge', () => {
    it('converts seconds to minutes', () => {
      const copy = { ageS: 300 }
      expect(verdictAge(copy)).toBe(5)
    })

    it('rounds to nearest minute', () => {
      const copy = { ageS: 329 }
      expect(verdictAge(copy)).toBe(5)
    })

    it('returns null for null ageS', () => {
      const copy = { ageS: null }
      expect(verdictAge(copy)).toBeNull()
    })

    it('returns null for non-finite ageS', () => {
      const copy = { ageS: Infinity }
      expect(verdictAge(copy)).toBeNull()
    })

    it('returns null for no copy', () => {
      expect(verdictAge(null)).toBeNull()
      expect(verdictAge(undefined)).toBeNull()
    })
  })

  describe('sourceLineCopy', () => {
    it('formats fresh data with machine name and minutes ago', () => {
      const copy = { ageS: 300, hostLabel: 'Desktop Mac' }
      expect(sourceLineCopy(copy)).toBe('From Desktop Mac, as of 5 min ago')
    })

    it('handles zero age', () => {
      const copy = { ageS: 0, hostLabel: 'Laptop' }
      expect(sourceLineCopy(copy)).toBe('From Laptop, as of just now')
    })

    it('handles hours and days', () => {
      const copy1h = { ageS: 3600, hostLabel: 'Desktop Mac' }
      expect(sourceLineCopy(copy1h)).toBe('From Desktop Mac, as of 1 h ago')

      const copy1d = { ageS: 86400, hostLabel: 'Desktop Mac' }
      expect(sourceLineCopy(copy1d)).toBe('From Desktop Mac, as of 1 days ago')
    })

    it('returns null for null copy', () => {
      expect(sourceLineCopy(null)).toBeNull()
    })

    it('falls back to unknown Mac when hostLabel is null', () => {
      const copy = { ageS: 300, hostLabel: null }
      expect(sourceLineCopy(copy)).toBe('From unknown Mac, as of 5 min ago')
    })

    it('omits age suffix when age is null but hostLabel exists', () => {
      const copy = { ageS: null, hostLabel: 'Desktop Mac' }
      expect(sourceLineCopy(copy)).toBe('From Desktop Mac')
    })
  })

  describe('staleBannerCopy', () => {
    it('returns null when not stale', () => {
      const copy = { stale: false }
      expect(staleBannerCopy(copy)).toBeNull()
    })

    it('returns producer unreachable text when stale and producerUnreachable is true', () => {
      const copy = { stale: true, producerUnreachable: true }
      expect(staleBannerCopy(copy)).toEqual({ text: 'Producer unreachable', icon: 'warning' })
    })

    it('returns no recent sweep text when stale but producer is reachable', () => {
      const copy = { stale: true, producerUnreachable: false }
      expect(staleBannerCopy(copy)).toEqual({ text: 'No recent sweep', icon: 'warning' })
    })

    it('returns null for null copy', () => {
      expect(staleBannerCopy(null)).toBeNull()
    })
  })

  describe('noDataLineCopy', () => {
    it('returns "No snapshot yet" when missing', () => {
      const copy = { missing: true }
      expect(noDataLineCopy(copy)).toBe('No snapshot yet')
    })

    it('returns "Snapshot is outdated" when legacy', () => {
      const copy = { legacy: true, missing: false }
      expect(noDataLineCopy(copy)).toBe('Snapshot is outdated')
    })

    it('returns "Producer unreachable" when producerUnreachable', () => {
      const copy = { legacy: false, missing: false, producerUnreachable: true }
      expect(noDataLineCopy(copy)).toBe('Producer unreachable')
    })

    it('returns null when copy has valid data', () => {
      const copy = { legacy: false, missing: false, producerUnreachable: false }
      expect(noDataLineCopy(copy)).toBeNull()
    })

    it('returns null for null copy', () => {
      expect(noDataLineCopy(null)).toBeNull()
    })

    it('prioritizes missing over legacy', () => {
      const copy = { missing: true, legacy: true }
      expect(noDataLineCopy(copy)).toBe('No snapshot yet')
    })
  })
})
