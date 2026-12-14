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

describe('clock and the "showing data from" line (marvin#1466)', () => {
  const at = new Date(2026, 11, 1, 10, 11).getTime() // local 10:11
  it('today is HH:MM, an earlier day carries its date', () => {
    expect(clock(at, at + 60_000)).toBe('10:11')
    expect(clock(at, at + 24 * 3600_000)).toBe('Dec 1 10:11')
  })
  it('the real gate refusal and githubState\'s cooldown both read "GitHub paused"', () => {
    expect(plainCause('gh-gate: API rate limit: interactive call deferred, cooldown until 08:12 (burst)')).toBe('GitHub paused')
    expect(plainCause('GitHub is cooling down after a rate limit; trying again shortly')).toBe('GitHub paused')
  })
  it('every project paused with a last good list: "GitHub paused ... showing data from 10:11"', () => {
    const errors = [{ repo: 'G-Eskayo/marvin', message: 'gh-gate: API rate limit: interactive call deferred, cooldown until 10:15' }]
    expect(prFetchBanner({ errors, projects: 1, lastGoodAt: at }, at + 5 * 60_000).text).toBe("Couldn't reach GitHub for all 1 projects (GitHub paused), showing data from 10:11.")
  })
})

describe('the peer feed path never hides errors (review findings on pr_fetch_status.js:30/32)', () => {
  const now = new Date(2026, 11, 1, 10, 20).getTime()
  const peer = (extra) => ({ from: 'peer', state: 'fresh', via: 'feed', dataAt: now - 30_000, ageMs: 30_000, text: 'x', ...extra })
  it('fresh feed, no errors: no banner', () => {
    expect(prFetchBanner({ errors: [], projects: 3, source: peer() }, now)).toBeNull()
  })
  it('fresh feed with a failing repo names the repo and its cause', () => {
    const b = prFetchBanner({ errors: [{ repo: 'G-Eskayo/nourished', message: 'HTTP 401' }], projects: 3, source: peer() }, now)
    expect(b.tone).toBe('amber')
    expect(b.text).toMatch(/nourished: GitHub sign-in expired/)
  })
  it('a fallback that also failed names the repos too, not a generic "from the other Mac"', () => {
    const b = prFetchBanner({ errors: [{ repo: 'G-Eskayo/a', message: 'ETIMEDOUT' }], projects: 2, source: peer({ state: 'stale', via: 'direct' }) }, now)
    expect(b.text).toMatch(/Couldn't read 1 project \(a: no network/)
    expect(b.text).not.toMatch(/other Mac/)
  })
  it('a direct fallback says how old the Mini\'s data is by the Mini\'s time, not when this Mac fetched it', () => {
    const b = prFetchBanner({ errors: [], projects: 2, lastGoodAt: now, source: peer({ state: 'stale', via: 'direct', dataAt: now - 8 * 60_000 }) }, now)
    expect(b.text).toBe('The Mini last read GitHub 8 min ago, so this list was read from GitHub directly.')
    expect(b.text).not.toMatch(/just now|older list/)
  })
  it('the status dot ignores the info line', () => {
    expect(reviewDotStatus({ status: 'green', fetch: { errors: [], projects: 2, source: peer({ state: 'missing', via: 'direct', dataAt: null }) } }, now)).toEqual({ dot: 'green', note: null })
  })
})

describe('the local feed path (marvin#1463): primary host reads github-feed.json locally', () => {
  const now = new Date(2026, 11, 1, 10, 20).getTime()
  const local = (extra) => ({ from: 'local', state: 'fresh', dataAt: now - 30_000, ageMs: 30_000, text: 'x', ...extra })
  it('fresh feed, no errors: no banner', () => {
    expect(prFetchBanner({ errors: [], projects: 3, source: local() }, now)).toBeNull()
  })
  it('fresh feed with a failing repo shows the actual error cause, not "not in feed yet"', () => {
    const b = prFetchBanner({ errors: [{ repo: 'G-Eskayo/nourished', message: 'HTTP 401' }], projects: 3, source: local() }, now)
    expect(b.tone).toBe('amber')
    expect(b.text).toMatch(/nourished: GitHub sign-in expired/)
    expect(b.text).not.toMatch(/not in.*feed/i)
  })
  it('stale feed says how old the data is and that it fell back to direct gh read', () => {
    const b = prFetchBanner({ errors: [], projects: 2, source: local({ state: 'stale', dataAt: now - 60_000 }) }, now)
    expect(b.text).toMatch(/The feed last updated 1 min ago.*so this list was read from GitHub directly/)
  })
  it('stale feed with errors shows the actual error causes and repos, not just age', () => {
    const b = prFetchBanner({ errors: [{ repo: 'G-Eskayo/marvin', message: 'ETIMEDOUT' }], projects: 2, source: local({ state: 'stale', dataAt: now - 60_000 }) }, now)
    expect(b.tone).toBe('amber')
    expect(b.text).toMatch(/Couldn't read 1 project \(marvin: no network/)
    expect(b.text).not.toMatch(/feed last updated.*1 min ago/)
  })
  it('missing feed without errors shows info tone (fallback succeeded)', () => {
    const b = prFetchBanner({ errors: [], projects: 2, source: local({ state: 'missing', dataAt: null }) }, now)
    expect(b.tone).toBe('info')
    expect(b.text).toMatch(/The local feed is unavailable.*read from GitHub directly/)
  })
  it('missing feed with errors shows the actual error causes and repos', () => {
    const b = prFetchBanner({ errors: [{ repo: 'G-Eskayo/clarity-captions', message: 'HTTP 403' }], projects: 2, source: local({ state: 'missing', dataAt: null }) }, now)
    expect(b.tone).toBe('amber')
    expect(b.text).toMatch(/Couldn't read 1 project \(clarity-captions: GitHub rate limit/)
  })
  it('the status dot ignores the info line', () => {
    expect(reviewDotStatus({ status: 'green', fetch: { errors: [], projects: 2, source: local({ state: 'fresh' }) } }, now)).toEqual({ dot: 'green', note: null })
  })
})
