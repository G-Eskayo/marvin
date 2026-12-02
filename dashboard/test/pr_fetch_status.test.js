import { describe, it, expect } from 'vitest'
import { reviewDotStatus, prFetchBanner, clock, plainCause } from '../src/lib/pr_fetch_status.js'

describe('plainCause: maps error messages to user-facing causes', () => {
  it('recognizes the gh-gate deferred/cooldown message as "GitHub paused"', () => {
    const msg = 'API rate limit: 5000 requests per hour. Limit expires in 1 minute. deferred, cooldown until 15:30'
    expect(plainCause(msg)).toBe('GitHub paused')
  })
  it('the deferred/cooldown pattern is checked before the generic rate-limit rule', () => {
    const deferredMsg = 'API rate limit: deferred, cooldown until 16:45'
    const genericMsg = 'API rate limit exceeded'
    expect(plainCause(deferredMsg)).toBe('GitHub paused')
    expect(plainCause(genericMsg)).toBe('GitHub rate limit')
  })
})

describe('reviewDotStatus', () => {
  const now = Date.now()

  it('returns dot as status and note as null when fetch is null', () => {
    const result = reviewDotStatus({ status: 'red', fetch: null }, now)
    expect(result).toEqual({ dot: 'red', note: null })
  })

  it('returns dot as status and note as null when no banner', () => {
    const result = reviewDotStatus({ status: 'blue', fetch: { errors: [], projects: 1 } }, now)
    expect(result).toEqual({ dot: 'blue', note: null })
  })

  it('returns dot as status and note as null when banner is info tone', () => {
    const fetch = {
      errors: [],
      projects: 1,
      source: { from: 'mini', state: 'fresh', text: 'Read from the Mini, 2 min ago.' }
    }
    const result = reviewDotStatus({ status: 'green', fetch }, now)
    expect(result).toEqual({ dot: 'green', note: null })
  })

  it('returns dot as grey with mini source text when banner is red with mini source', () => {
    const fetch = {
      errors: [{ repo: 'test/repo', message: 'connection error' }],
      projects: 1,
      lastGoodAt: now - 5 * 60_000,
      source: { from: 'mini', state: 'missing', text: "The Mini isn't answering." }
    }
    const result = reviewDotStatus({ status: 'red', fetch }, now)
    expect(result.dot).toBe('grey')
    expect(result.note).toBe("The Mini isn't answering.")
  })

  it('returns dot as grey with fallback text when banner is red without mini source', () => {
    const fetch = {
      errors: Array.from({ length: 3 }, (_, i) => ({
        repo: `G-Eskayo/r${i}`,
        message: 'HTTP 401'
      })),
      projects: 3,
      lastGoodAt: null
    }
    const result = reviewDotStatus({ status: 'blue', fetch }, now)
    expect(result.dot).toBe('grey')
    expect(result.note).toBe("Couldn't reach GitHub")
  })

  it('returns dot as status with amber banner text when banner is amber', () => {
    const fetch = {
      errors: [{ repo: 'G-Eskayo/nourished', message: 'HTTP 429' }],
      projects: 3,
      lastGoodAt: now - 10_000
    }
    const result = reviewDotStatus({ status: 'blue', fetch }, now)
    expect(result.dot).toBe('blue')
    expect(result.note).toMatch(/Couldn't read.*nourished/)
  })
})

describe('clock: formats time in local timezone, not UTC', () => {
  it('formats hours and minutes using local time (getHours/getMinutes, not UTC variants)', () => {
    // Create a known timestamp
    const d = new Date('2026-12-01T14:35:00')
    const ms = d.getTime()
    // Expected output is the local time at this moment
    const expected = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
    expect(clock(ms)).toBe(expected)
  })
  it('uses local timezone: a 2:00 AM UTC moment is not 02:00 on Mountain time', () => {
    // This test verifies the fix: we use getHours() not getUTCHours()
    const d = new Date('2026-01-01T02:00:00Z') // 2 AM UTC
    const ms = d.getTime()
    const result = clock(ms)

    // Expected: use local time, not UTC
    const localH = String(d.getHours()).padStart(2, '0')
    const localM = String(d.getMinutes()).padStart(2, '0')
    const expected = `${localH}:${localM}`

    // Expected would fail (show UTC) if the implementation uses getUTCHours()
    const utcH = String(d.getUTCHours()).padStart(2, '0')
    const utcM = String(d.getUTCMinutes()).padStart(2, '0')
    const wrongIfUTC = `${utcH}:${utcM}`

    expect(result).toBe(expected)
    // Verify that our expected value differs from the UTC variant (or we're on UTC TZ, so this test is weak)
    // This ensures we didn't accidentally use UTC
    if (expected !== wrongIfUTC) {
      expect(result).not.toBe(wrongIfUTC)
    }
  })
  it('the prFetchBanner uses clock() for timestamps, not a relative "X min ago"', () => {
    const now = Date.now()
    // Create a banner with an actual error so it's not null and we test the banner
    const banner = prFetchBanner({ errors: [{ repo: 'G-Eskayo/test', message: 'HTTP 429' }], projects: 1, lastGoodAt: now - 5 * 60_000 }, now)
    // Should have a time like "14:35", not "5 min ago"
    expect(banner).not.toBeNull()
    expect(banner.text).toMatch(/from \d{2}:\d{2}/)
  })
})
