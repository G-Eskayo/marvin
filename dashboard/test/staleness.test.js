import { describe, it, expect } from 'vitest'
import { STALE_AFTER_MS, stalenessOpacity } from '../src/lib/staleness.js'

const NOW = Date.parse('2026-10-30T12:00:00Z')

describe('staleness', () => {
  it('STALE_AFTER_MS is 30 minutes', () => {
    expect(STALE_AFTER_MS).toBe(30 * 60 * 1000)
  })
  it('stalenessOpacity returns 1 for fresh checks, fades to 0.35', () => {
    // Fresh (within STALE_AFTER_MS)
    expect(stalenessOpacity(new Date(NOW).toISOString(), NOW)).toBe(1)
    // Just stale (1 minute over)
    expect(stalenessOpacity(new Date(NOW - STALE_AFTER_MS - 60_000).toISOString(), NOW)).toBeLessThan(1)
    expect(stalenessOpacity(new Date(NOW - STALE_AFTER_MS - 60_000).toISOString(), NOW)).toBeGreaterThan(0.35)
    // Very stale (4x the threshold)
    expect(stalenessOpacity(new Date(NOW - STALE_AFTER_MS * 4).toISOString(), NOW)).toBe(0.35)
    // Never checked
    expect(stalenessOpacity(null, NOW)).toBe(0.35)
    // Invalid date
    expect(stalenessOpacity('junk', NOW)).toBe(0.35)
  })
})
