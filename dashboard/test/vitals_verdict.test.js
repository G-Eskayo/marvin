import { describe, it, expect } from 'vitest'
import { verdictAge } from '../src/lib/vitals_verdict.js'

describe('verdictAge', () => {
  it('returns null values for missing copy', () => {
    const result = verdictAge(null)
    expect(result).toEqual({ stale: false, ago: null, old: null })
  })

  it('returns null values for empty object', () => {
    const result = verdictAge({})
    expect(result).toEqual({ stale: false, ago: null, old: null })
  })

  it('formats fresh copy (seconds)', () => {
    const copy = { ageS: 20, stale: false }
    const result = verdictAge(copy)
    expect(result.stale).toBe(false)
    expect(result.ago).toBe('20 s ago')
    expect(result.old).toBe('20 s old')
  })

  it('formats fresh copy (minutes)', () => {
    const copy = { ageS: 300, stale: false }
    const result = verdictAge(copy)
    expect(result.stale).toBe(false)
    expect(result.ago).toBe('5 min ago')
    expect(result.old).toBe('5 min old')
  })

  it('formats fresh copy (hours)', () => {
    const copy = { ageS: 7200, stale: false }
    const result = verdictAge(copy)
    expect(result.stale).toBe(false)
    expect(result.ago).toBe('2 h ago')
    expect(result.old).toBe('2 h old')
  })

  it('marks stale copies', () => {
    const copy = { ageS: 1500, stale: true }
    const result = verdictAge(copy)
    expect(result.stale).toBe(true)
    expect(result.old).toBe('25 min old')
  })

  it('handles null ageS gracefully', () => {
    const copy = { ageS: null, stale: false }
    const result = verdictAge(copy)
    expect(result.stale).toBe(false)
    expect(result.ago).toBeNull()
    expect(result.old).toBeNull()
  })

  it('handles undefined ageS gracefully', () => {
    const copy = { stale: false }
    const result = verdictAge(copy)
    expect(result.stale).toBe(false)
    expect(result.ago).toBeNull()
    expect(result.old).toBeNull()
  })

  it('handles zero ageS', () => {
    const copy = { ageS: 0, stale: false }
    const result = verdictAge(copy)
    expect(result.old).toBe('0 s old')
    expect(result.ago).toBe('0 s ago')
  })

  it('rounds down age in minutes and hours', () => {
    const copy = { ageS: 359, stale: false } // 5:59, should round to 5 min
    const result = verdictAge(copy)
    expect(result.old).toBe('5 min old')
  })

  it('rounds down age in hours', () => {
    const copy = { ageS: 7140, stale: false } // 1 h 59 m (1*3600 + 59*60), should round to 1 h
    const result = verdictAge(copy)
    expect(result.old).toBe('1 h old')
  })
})
