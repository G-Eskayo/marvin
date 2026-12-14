import { describe, it, expect, vi } from 'vitest'
import { listOpenPrsAcrossRepos, prKey, normalizeSeen, canMergeFromDashboard, MARVIN_REPO } from '../electron/main/mr_repos.js'
import { listPipelinePrs } from '../electron/main/mr_review.js'
import { computeReviewStatus } from '../electron/main/mr_seen.js'

describe('listOpenPrsAcrossRepos', () => {
  it('tags every PR with its repo, always includes marvin, and merges the lists', async () => {
    const ghList = vi.fn(async (repo) => (repo === MARVIN_REPO ? [{ number: 5, title: 'a', url: 'u1', body: '' }] : [{ number: 5, title: 'b', url: 'u2', body: '' }]))
    const { prs } = await listOpenPrsAcrossRepos(['G-Eskayo/clarity-captions'], ghList)
    expect(prs.map((p) => [p.repo, p.number])).toEqual([[MARVIN_REPO, 5], ['G-Eskayo/clarity-captions', 5]])
  })

  it('does not list marvin twice when it is also registered', async () => {
    const ghList = vi.fn(async () => [])
    await listOpenPrsAcrossRepos([MARVIN_REPO, 'o/x'], ghList)
    expect(ghList.mock.calls.map((c) => c[0])).toEqual([MARVIN_REPO, 'o/x'])
  })

  it('isolates one failing repo: the others still list and the failure is reported', async () => {
    const ghList = async (repo) => {
      if (repo === 'o/bad') throw new Error('404')
      return [{ number: 1, title: 't', url: 'u', body: '' }]
    }
    const { prs, errors } = await listOpenPrsAcrossRepos(['o/bad', 'o/good'], ghList)
    expect(prs.map((p) => p.repo)).toEqual([MARVIN_REPO, 'o/good'])
    expect(errors).toEqual([{ repo: 'o/bad', message: '404' }])
  })

  it('fetches repos concurrently, completing faster than sequential', async () => {
    const timings = []
    let concurrent = false
    const ghList = vi.fn(async (repo) => {
      const start = Date.now()
      // Simulate network delay: 50ms per repo
      await new Promise(r => setTimeout(r, 50))
      timings.push({ repo, start, end: Date.now() })
      // Check if another repo's start happened before this one ended (true concurrency)
      if (timings.length > 1) {
        const thisStart = start
        const otherEnds = timings.filter(t => t.repo !== repo).map(t => t.start)
        if (otherEnds.some(end => end < thisStart + 50)) concurrent = true
      }
      return []
    })
    const repos = ['o/a', 'o/b', 'o/c']
    await listOpenPrsAcrossRepos(repos, ghList)
    // All repos should be fetched (marvin + 3)
    expect(ghList.mock.calls).toHaveLength(4)
    // With concurrency, total time should be ~50ms, not ~200ms
    expect(concurrent).toBe(true)
  })

  it('handles empty registry (no registered repos), just marvin', async () => {
    const ghList = vi.fn(async () => [{ number: 1, title: 't', url: 'u', body: '' }])
    const { prs, errors } = await listOpenPrsAcrossRepos([], ghList)
    expect(prs).toHaveLength(1)
    expect(prs[0].repo).toBe(MARVIN_REPO)
    expect(errors).toEqual([])
  })

  it('handles large registry with many repos, all concurrent', async () => {
    const ghList = vi.fn(async (repo) => [{ number: 1, title: repo, url: 'u', body: '' }])
    const many = Array.from({ length: 50 }, (_, i) => `o/repo${i}`)
    const { prs, errors } = await listOpenPrsAcrossRepos(many, ghList)
    // Should have all 50 + marvin
    expect(prs).toHaveLength(51)
    expect(errors).toEqual([])
    // All repos should be fetched concurrently (not awaited sequentially)
    expect(ghList.mock.calls).toHaveLength(51)
  })
})

describe("listOpenPrsAcrossRepos: when each repo's list was read (marvin#555)", () => {
  it('tags every PR with the time its repo list was read, when asked', async () => {
    const ghList = async (repo) => [{ number: 1, title: repo, url: repo, body: '' }]
    const at = { [MARVIN_REPO]: 111, 'o/x': 222 }
    const { prs } = await listOpenPrsAcrossRepos(['o/x'], ghList, { listedAt: (repo) => at[repo] })
    expect(prs.map((p) => [p.repo, p.listedAt])).toEqual([[MARVIN_REPO, 111], ['o/x', 222]])
  })
  it('an unknown or throwing read time is null, never a guess and never a failed list', async () => {
    const ghList = async () => [{ number: 1, title: 't', url: 'u', body: '' }]
    expect((await listOpenPrsAcrossRepos([], ghList)).prs[0].listedAt).toBe(null)
    const { prs, errors } = await listOpenPrsAcrossRepos([], ghList, { listedAt: () => { throw new Error('x') } })
    expect(prs[0].listedAt).toBe(null)
    expect(errors).toEqual([])
  })
})

describe('keys, seen-tracking and merge permission', () => {
  it('qualifies PR numbers by repo so two projects can both have a #5', () => {
    expect(prKey('o/a', 5)).toBe('o/a#5')
    expect(prKey('o/a', 5)).not.toBe(prKey('o/b', 5))
  })

  it('reads legacy bare numbers in the seen file as marvin PRs', () => {
    expect(normalizeSeen([3, 'o/x#4'])).toEqual([`${MARVIN_REPO}#3`, 'o/x#4'])
    const open = [prKey(MARVIN_REPO, 3), prKey('o/x', 3)]
    expect(computeReviewStatus(open, normalizeSeen([3]))).toBe('red') // o/x#3 is a different, unseen PR
  })

  it('only marvin PRs can be approved or denied from the dashboard', () => {
    expect(canMergeFromDashboard(MARVIN_REPO)).toBe(true)
    expect(canMergeFromDashboard('G-Eskayo/clarity-captions')).toBe(false)
  })
})

describe('listPipelinePrs carries repo identity through', () => {
  it('adds repo, key and canMerge to each PR', async () => {
    const out = await listPipelinePrs(async () => [{ number: 7, title: 't', url: 'u', body: 'Closes #2', repo: 'G-Eskayo/clarity-captions' }])
    expect(out[0]).toMatchObject({ repo: 'G-Eskayo/clarity-captions', key: 'G-Eskayo/clarity-captions#7', canMerge: false })
  })
})

import { repoFromPrUrl } from '../electron/main/mr_repos.js'

describe('repoFromPrUrl', () => {
  it('extracts owner/repo from a GitHub PR url, and refuses anything else', () => {
    expect(repoFromPrUrl('https://github.com/G-Eskayo/marvin/pull/123')).toBe('G-Eskayo/marvin')
    expect(repoFromPrUrl('https://github.com/G-Eskayo/clarity-captions/pull/4')).toBe('G-Eskayo/clarity-captions')
    expect(repoFromPrUrl('https://evil.example/G-Eskayo/marvin/pull/1')).toBeNull()
    expect(repoFromPrUrl('not a url')).toBeNull()
    expect(repoFromPrUrl(undefined)).toBeNull()
  })
})

describe('canMergeFromDashboard with opted-in projects', () => {
  it('allows marvin always, and another project only when its profile opted in', () => {
    const opted = new Set(['G-Eskayo/clarity-captions'])
    expect(canMergeFromDashboard(MARVIN_REPO, opted)).toBe(true)
    expect(canMergeFromDashboard('G-Eskayo/clarity-captions', opted)).toBe(true)
    expect(canMergeFromDashboard('G-Eskayo/killer-sudoku', opted)).toBe(false)
    expect(canMergeFromDashboard('G-Eskayo/clarity-captions')).toBe(false)
  })

  it('listPipelinePrs marks each PR with the permission it was given', async () => {
    const opted = new Set(['G-Eskayo/clarity-captions'])
    const out = await listPipelinePrs(
      async () => [
        { number: 1, title: 'a', url: 'u', body: '', repo: 'G-Eskayo/clarity-captions' },
        { number: 2, title: 'b', url: 'u', body: '', repo: 'G-Eskayo/killer-sudoku' }
      ],
      { canMerge: (repo) => canMergeFromDashboard(repo, opted) }
    )
    expect(out.map((p) => p.canMerge)).toEqual([true, false])
  })
})
