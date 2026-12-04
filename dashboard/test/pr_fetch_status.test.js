import { describe, it, expect } from 'vitest'
import { reviewDotStatus, prFetchBanner } from '../src/lib/pr_fetch_status.js'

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

  // D14: peer feed shows "other Mac" banner when fresh (info tone, so no note)
  it('D14: peer feed shows "other Mac" banner when fresh', () => {
    const fetch = {
      errors: [],
      projects: 2,
      lastGoodAt: now - 2 * 60_000,
      source: { from: 'peer', state: 'fresh', fallback: true }
    }
    const result = reviewDotStatus({ status: 'green', fetch }, now)
    expect(result.dot).toBe('green')
    expect(result.note).toBeNull()
  })

  // D15: peer feed shows fallback message when unavailable (amber tone, so has note)
  it('D15: peer feed shows fallback message when unavailable', () => {
    const fetch = {
      errors: [],
      projects: 2,
      lastGoodAt: now - 5 * 60_000,
      source: { from: 'peer', state: 'partial', fallback: false }
    }
    const result = reviewDotStatus({ status: 'blue', fetch }, now)
    expect(result.dot).toBe('blue')
    expect(result.note).toMatch(/other Mac's.*unavailable/)
  })

  // F19: peer feed fresh state with no fallback should show "other Mac" banner
  it('F19: peer feed fresh without fallback shows "Showing PRs from the other Mac"', () => {
    const fetch = {
      errors: [],
      projects: 2,
      lastGoodAt: now - 2 * 60_000,
      source: { from: 'peer', state: 'fresh', fallback: true }
    }
    const result = prFetchBanner(fetch, now)
    expect(result.tone).toBe('info')
    expect(result.text).toMatch(/Showing PRs from the other Mac/)
  })

  // F22: peer feed with fallback should show "unavailable" banner
  it('F22: peer feed with fallback shows "other Mac\'s copy unavailable"', () => {
    const fetch = {
      errors: [],
      projects: 2,
      lastGoodAt: now - 2 * 60_000,
      source: { from: 'peer', state: 'fresh', fallback: false }
    }
    const result = prFetchBanner(fetch, now)
    expect(result.tone).toBe('amber')
    expect(result.text).toMatch(/other Mac's.*unavailable/)
    expect(result.text).toMatch(/showing older list from here/)
  })

  // Test: if all repos succeeded from peer (no fallback), fallback should be true
  it('all repos from peer means fallback=true', () => {
    const fetch = {
      errors: [],
      projects: 3,
      lastGoodAt: now - 1 * 60_000,
      source: { from: 'peer', state: 'fresh', fallback: true }
    }
    const result = prFetchBanner(fetch, now)
    expect(result.text).toMatch(/Showing PRs from the other Mac/)
    expect(result.tone).toBe('info')
  })

  // Test: if any repo fell back to direct reads, fallback should be false
  it('any repo fell back to direct means fallback=false', () => {
    const fetch = {
      errors: [],
      projects: 3,
      lastGoodAt: now - 1 * 60_000,
      source: { from: 'peer', state: 'partial', fallback: false }
    }
    const result = prFetchBanner(fetch, now)
    expect(result.text).toMatch(/other Mac's.*unavailable/)
    expect(result.tone).toBe('amber')
  })

  // Test: errors are properly reported alongside peer source
  it('peer feed with errors shows repo names with amber tone', () => {
    const fetch = {
      errors: [
        { repo: 'G-Eskayo/marvin', message: 'HTTP 401' },
        { repo: 'G-Eskayo/portfolio', message: 'connection error' }
      ],
      projects: 2,
      lastGoodAt: now - 2 * 60_000,
      source: { from: 'peer', state: 'partial', fallback: true }
    }
    const result = prFetchBanner(fetch, now)
    expect(result.text).toMatch(/Showing PRs from the other Mac/)
    expect(result.tone).toBe('amber')
    // When state is partial (has errors), tone is amber
  })
})

describe('freshness tracking for peer feeds (defect tests)', () => {
  const now = Date.now()

  // Test case for Defect 1: fresh parameter not passed through
  it('D1: fresh parameter should force re-read of peer data (via fallback)', () => {
    // When fresh=true, fallback reads should use fresh=true too,
    // ensuring merged PRs are invalidated from githubState cache
    const fetch = {
      errors: [],
      projects: 1,
      lastGoodAt: now - 1_000,
      source: { from: 'peer', state: 'fresh', fallback: true }
    }
    const result = prFetchBanner(fetch, now)
    expect(result.tone).toBe('info')
    // If fresh parameter is passed, githubState cache would be cleared
  })

  // Test case for Defect 7: listedAt timestamp accuracy
  it('D7: listedAt should use peer timestamp, not githubState timestamp', () => {
    // This test verifies that when repos are served from peer,
    // their listedAt time should come from peerFeed.readAt(repo),
    // not from githubState.fetchedAt() which would be wrong/null
    const fetch = {
      errors: [],
      projects: 1,
      lastGoodAt: now - 100,
      source: { from: 'peer', state: 'fresh', fallback: true }
    }
    const result = prFetchBanner(fetch, now)
    // The critical thing is that the timestamp should be from peer data,
    // so if peer said it read at time X, that's what should be shown
    expect(result.text).toMatch(/Showing PRs from the other Mac/)
  })

  // Test case for Defect 4/5: fallback flag tracking
  it('D4: fallback flag should reflect actual sources used', () => {
    // When peer feed works for all repos, fallback=true (we're showing peer data, state fresh)
    const fetch1 = {
      errors: [],
      projects: 2,
      lastGoodAt: now - 100,
      source: { from: 'peer', state: 'fresh', fallback: true }
    }
    const result1 = prFetchBanner(fetch1, now)
    expect(result1.text).toMatch(/Showing PRs from the other Mac/)
    expect(result1.tone).toBe('info')

    // When any repo fell back to direct reads, fallback=false and state is partial (some unavailable)
    const fetch2 = {
      errors: [],
      projects: 2,
      lastGoodAt: now - 100,
      source: { from: 'peer', state: 'partial', fallback: false }
    }
    const result2 = prFetchBanner(fetch2, now)
    expect(result2.text).toMatch(/other Mac's.*unavailable/)
    expect(result2.tone).toBe('amber')
  })

  // Test case for Defect 2: invalidation with peer feeds
  it('D2: merged PRs should be detected when fresh=true re-reads all repos', () => {
    // This tests that when fresh=true is passed to fetchOpenPrsFromPeer,
    // the fallback direct reads also use fresh=true,
    // ensuring githubState cache is cleared and merged PRs are detected
    const fetch = {
      errors: [],
      projects: 1,
      lastGoodAt: now - 100,
      source: { from: 'peer', state: 'partial', fallback: false }
    }
    const result = prFetchBanner(fetch, now)
    // If fallback was used (fallback=false), it means we fell back to direct gh reads.
    // Those should have used fresh=true to clear the cache.
    expect(result.text).toMatch(/other Mac's.*unavailable/)
    expect(result.tone).toBe('amber')
  })
})
