import { describe, it, expect, vi, afterEach } from 'vitest'
import { createGithubState } from '../electron/main/github_state.js'
import { createRemoteFeedSource, createFeedSource } from '../electron/main/github_feed.js'
import { createGithubReads, readOpenPrsList, createFollowUp } from '../electron/main/github_reads.js'
import { prFetchBanner } from '../src/lib/pr_fetch_status.js'
import { mkdtempSync, writeFileSync, utimesSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'

// marvin#1466: the laptop (a Mac that isn't the GitHub producer) reads open PRs and boards from the Mini's feed, with a
// direct gh read only when the feed is stale or the Mini is unreachable. These drive the real reader, the real
// githubState and the real remote feed source; only gh and the HTTP GET are stubbed.

const MIN = 60_000
const T = 1_800_000_000_000
const A = 'G-Eskayo/marvin'
const B = 'G-Eskayo/clarity-captions'
const pr = (repo, n, extra = {}) => ({ number: n, title: `PR ${n}`, url: `https://github.com/${repo}/pull/${n}`, headRefOid: `h${n}`, ...extra })
const board = (n) => ({ issues: [{ number: n, state: 'OPEN' }], prs: [], holdComments: {} })

function feedAt(t, { prs = { [A]: [pr(A, 1), pr(A, 2)], [B]: [pr(B, 7)] }, at = t - 10 * MIN, alive = t - 20_000 } = {}) {
  const repos = {}
  for (const [repo, list] of Object.entries(prs)) repos[repo] = { prs: { at, value: list }, board: { at, value: board(list.length) } }
  return { version: 1, host: 'mac-mini-1', alive_at: alive, repos }
}

const tempDirs = new Set()
function localFeedFile(content, { mtimeMs } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'gh-feed-'))
  tempDirs.add(dir)
  const p = join(dir, 'github-feed.json')
  writeFileSync(p, typeof content === 'string' ? content : JSON.stringify(content))
  if (mtimeMs) utimesSync(p, mtimeMs / 1000, mtimeMs / 1000)
  return p
}

function rig({ feed = feedAt(T), clock = { t: T }, gh = null, noFeed = false } = {}) {
  const calls = { list: [], board: [], get: 0 }
  let answer = typeof feed === 'function' ? feed : async () => feed
  const remote = noFeed ? null : createRemoteFeedSource({ host: 'mini', fetchCopy: async () => { calls.get += 1; return answer() }, now: () => clock.t })
  const state = createGithubState({ now: () => clock.t, cooldownUntil: () => 0 })
  const ghList = (light) => async (repo) => {
    calls.list.push({ repo, light })
    if (gh) return gh(repo, light)
    return [pr(repo, 99, { title: 'from gh' })]
  }
  const boardFetch = async (repo) => { calls.board.push(repo); return board(42) }
  const reads = createGithubReads({ githubState: state, feed: remote, ghList, now: () => clock.t })
  // Carries the last status forward, as index.js does with prFetch.
  let previous = null
  const list = async (opts = {}) => {
    const got = await readOpenPrsList({ repos: [A, B], reads, previous, ...opts, now: () => clock.t })
    previous = got.status
    return got
  }
  return { reads, state, calls, clock, list, boardFetch, setFeed: (f) => { answer = typeof f === 'function' ? f : async () => f } }
}

describe('feed fresh: zero direct PR or board list calls', () => {
  it('a list and a board come from the feed and gh is never asked, however many reads', async () => {
    const r = rig()
    for (let i = 0; i < 10; i += 1) {
      const got = await r.list()
      expect(got.prs.map((p) => p.number).sort()).toEqual([1, 2, 7])
      expect(await r.reads.board(A, r.boardFetch)).toEqual(board(2))
    }
    expect(r.calls.list).toEqual([])
    expect(r.calls.board).toEqual([])
    expect(r.calls.get).toBe(1) // one GET to the Mini per minute, not per read
  })
  it('light lists are cut from the same feed entry', async () => {
    const r = rig()
    const got = await r.list({ light: true })
    expect(Object.keys(got.prs[0]).sort()).toEqual(['listedAt', 'number', 'repo', 'title', 'url'])
    expect(r.calls.list).toEqual([])
  })
  it('listedAt and checkedAt-style math are finite numbers from the feed entry, and the result clones over IPC', async () => {
    const r = rig()
    const got = await r.list()
    for (const p of got.prs) {
      expect(p.listedAt).toBe(T - 10 * MIN)
      expect(Number.isFinite(Math.max(p.listedAt || 0, 0))).toBe(true)
    }
    expect(() => structuredClone(got)).not.toThrow()
  })
  it('status: no errors, from the peer, lastGoodAt is the Mini\'s data time (not this Mac\'s clock), and no banner', async () => {
    const r = rig()
    const got = await r.list()
    expect(got.status.errors).toEqual([])
    expect(got.status.source).toMatchObject({ from: 'peer', state: 'fresh', via: 'feed' })
    expect(got.status.lastGoodAt).toBe(T - 20_000)
    expect(prFetchBanner(got.status, T)).toBeNull()
  })
  it('a repo the feed doesn\'t carry yet falls back alone; the rest stay on the feed', async () => {
    const r = rig({ feed: feedAt(T, { prs: { [A]: [pr(A, 1)] } }) })
    const got = await r.list()
    expect(r.calls.list.map((c) => c.repo)).toEqual([B])
    expect(got.prs.find((p) => p.repo === B).title).toBe('from gh')
    expect(got.prs.find((p) => p.repo === A).number).toBe(1)
  })
})

describe('feed stale or the Mini down: one direct read, labelled as such', () => {
  it('a 6-minute-old feed reads each repo from gh once and says so in the banner', async () => {
    const r = rig({ feed: feedAt(T, { alive: T - 6 * MIN }) })
    const got = await r.list()
    expect(r.calls.list.map((c) => c.repo).sort()).toEqual([A, B].sort())
    expect(got.status.source).toMatchObject({ from: 'peer', state: 'stale', via: 'direct' })
    const b = prFetchBanner(got.status, T)
    expect(b.tone).toBe('info')
    expect(b.text).toMatch(/read from GitHub directly/)
    expect(b.text).toMatch(/6 min/)
    // memory answers the next read: still one direct call per repo
    await r.list()
    expect(r.calls.list).toHaveLength(2)
  })
  it('the Mini unreachable from the start: direct, labelled "isn\'t answering"', async () => {
    const r = rig({ feed: null })
    const got = await r.list()
    expect(r.calls.list).toHaveLength(2)
    expect(prFetchBanner(got.status, T).text).toMatch(/isn.t answering.*read from GitHub directly/)
  })
  it('the fallback banner is not the "older list" wording: it is a current, direct read', async () => {
    const r = rig({ feed: null })
    const got = await r.list()
    expect(prFetchBanner(got.status, T).text).not.toMatch(/older list/)
  })
})

describe('a gh read refused, timing out or erroring keeps the last good list', () => {
  const paused = () => { throw new Error('gh-gate: API rate limit: interactive call deferred, cooldown until 10:15 (burst)') }

  it('feed stale and gh paused: the last good list stays, the banner names every repo and cause and shows "from HH:MM"', async () => {
    const clock = { t: T }
    let refuse = false
    const r = rig({ feed: null, clock, gh: (repo) => { if (refuse) paused(); return [pr(repo, 3)] } })
    const first = await r.list()
    expect(first.prs).toHaveLength(2)
    refuse = true
    clock.t += 31 * MIN // past the safety refresh, so memory re-reads and is refused
    const got = await r.list()
    expect(got.prs.map((p) => p.number)).toEqual([3, 3])
    expect(got.status.errors.map((e) => e.repo).sort()).toEqual([A, B].sort())
    const b = prFetchBanner(got.status, clock.t)
    expect(b.tone).toBe('red')
    expect(b.text).toMatch(/GitHub paused/)
    expect(b.text).toMatch(/showing data from \d{2}:\d{2}/i)
    expect(b.text).not.toMatch(/no PRs|nothing/i)
  })
  it('feed fresh but one repo missing from it and gh refuses that repo: that repo is named, never silently dropped', async () => {
    const r = rig({ feed: feedAt(T, { prs: { [A]: [pr(A, 1)] } }), gh: paused })
    const got = await r.list()
    expect(got.status.errors.map((e) => e.repo)).toEqual([B])
    const b = prFetchBanner(got.status, T)
    expect(b.tone).toBe('amber')
    expect(b.text).toMatch(/clarity-captions/)
    expect(b.text).toMatch(/GitHub paused/)
  })
  it('no last good data yet (fresh install, feed down, gh paused): "can\'t reach GitHub yet", not "nothing here"', async () => {
    const r = rig({ feed: null, gh: paused })
    const got = await r.list()
    expect(got.prs).toEqual([])
    const b = prFetchBanner(got.status, T)
    expect(b.tone).toBe('red')
    expect(b.text).toMatch(/Can.t reach GitHub yet/i)
    expect(b.text).not.toMatch(/no PRs|nothing to review/i)
  })
})

describe('`fresh` (a merge) is honoured on the feed path', () => {
  // GitHub's own answer, changed under the feed: PR 2 merged.
  const merged = { [A]: [pr(A, 1)], [B]: [pr(B, 7)] }
  it('fresh reads gh directly even while the feed is fresh, and a merged PR is gone at once', async () => {
    const r = rig({ gh: (repo) => merged[repo] })
    await r.list()
    expect(r.calls.list).toEqual([])
    const got = await r.list({ fresh: true })
    expect(r.calls.list.map((c) => c.repo).sort()).toEqual([A, B].sort())
    expect(got.prs.map((p) => p.number).sort((x, y) => x - y)).toEqual([1, 7])
  })
  it('after the fresh read, the feed\'s older copy does not bring the merged PR back', async () => {
    const r = rig({ gh: (repo) => merged[repo] })
    await r.list()
    await r.list({ fresh: true })
    r.clock.t += 2 * MIN // the feed cache expires and is fetched again: the Mini hasn't caught up yet (same `at`)
    r.setFeed(feedAt(r.clock.t, { at: T - 10 * MIN }))
    const got = await r.list()
    expect(got.prs.map((p) => p.number).sort((x, y) => x - y)).toEqual([1, 7])
    expect(r.calls.list).toHaveLength(2) // only the fresh read's two
  })
  it('once the Mini re-reads the repo (a newer `at`), the feed wins again', async () => {
    const r = rig({ gh: (repo) => merged[repo] })
    await r.list()
    await r.list({ fresh: true })
    r.clock.t += 2 * MIN
    r.setFeed(feedAt(r.clock.t, { at: r.clock.t - 10_000, prs: { [A]: [pr(A, 1), pr(A, 8)], [B]: [pr(B, 7)] } }))
    const got = await r.list()
    expect(got.prs.map((p) => p.number).sort((x, y) => x - y)).toEqual([1, 7, 8])
  })
})

describe('a PR opened or merged shows via the feed', () => {
  it('within a minute: the next read after the cache window carries the Mini\'s new list, with no gh call', async () => {
    const r = rig()
    await r.list()
    r.clock.t += MIN + 1
    r.setFeed(feedAt(r.clock.t, { at: r.clock.t - 5_000, prs: { [A]: [pr(A, 1), pr(A, 2), pr(A, 3)], [B]: [] } }))
    const got = await r.list()
    expect(got.prs.map((p) => p.number).sort()).toEqual([1, 2, 3])
    expect(r.calls.list).toEqual([])
  })
  it('a local write (patch) made on this Mac is kept until the Mini\'s copy is newer', async () => {
    const r = rig()
    await r.list()
    r.state.patch('prs', A, (list) => list.filter((p) => p.number !== 2))
    r.clock.t += MIN + 1
    r.setFeed(feedAt(r.clock.t, { at: T - 10 * MIN })) // same `at`: the Mini hasn't re-read A yet
    expect((await r.list()).prs.filter((p) => p.repo === A).map((p) => p.number)).toEqual([1])
  })
})

describe('without a peer feed (the Mini itself) nothing changes', () => {
  it('reads gh through githubState per kind, as before', async () => {
    const r = rig({ noFeed: true })
    const got = await r.list({ light: true })
    expect(r.calls.list.every((c) => c.light)).toBe(true)
    expect(got.status.source).toBeNull()
    expect(got.status.lastGoodAt).toBe(T)
  })
})

describe('background mode opt-in/opt-out regression tests', () => {
  it('main display list with background:true returns stale value and refreshes in background', async () => {
    const r = rig()
    // First read
    const first = await r.list()
    expect(first.prs).toHaveLength(3)
    // Change something to mark stale
    r.state.changed(A)
    // With background: true, should return immediately with stale value
    const backgroundRead = r.list({ background: true })
    // Should complete quickly (not awaiting the refresh)
    const result = await backgroundRead
    expect(result.prs).toHaveLength(3)
  })

  it('approvePrs fresh path blocks completely, never uses background', async () => {
    const r = rig({ noFeed: true })
    let callCount = 0
    const ghList = (light) => async (repo) => {
      callCount++
      return [pr(repo, 99)]
    }
    const reads = createGithubReads({ githubState: r.state, feed: null, ghList, now: () => r.clock.t })
    // Fresh read should block and fetch
    await reads.openPrs(A, { fresh: true, background: false })
    expect(callCount).toBe(1)
    // Fresh read with background option should still block (fresh always reads)
    await reads.openPrs(A, { fresh: true, background: true })
    expect(callCount).toBe(2)
  })

  it('other call sites default to blocking, never background', async () => {
    const r = rig({ noFeed: true })
    let callCount = 0
    const ghList = (light) => async (repo) => {
      callCount++
      return [pr(repo, 99)]
    }
    const reads = createGithubReads({ githubState: r.state, feed: null, ghList, now: () => r.clock.t })
    // First read to populate
    await reads.openPrs(A)
    const beforeCount = callCount
    // Change to mark stale
    r.state.changed(A)
    // Default call (no background) should block and fetch
    const result = await reads.openPrs(A)
    expect(callCount).toBeGreaterThan(beforeCount)
  })
})

describe('local feed path (marvin#1463): primary host reads github-feed.json locally', () => {
  afterEach(() => {
    for (const dir of tempDirs) {
      rmSync(dir, { recursive: true, force: true })
    }
    tempDirs.clear()
  })

  function rigLocal({ feed = feedAt(T), clock = { t: T }, gh = null } = {}) {
    const calls = { list: [], board: 0, reads: 0 }
    const feedPath = localFeedFile(feed, { mtimeMs: clock.t - MIN })
    const local = createFeedSource({ path: feedPath, staleMs: 5 * MIN, from: 'local', now: () => clock.t })
    const state = createGithubState({ now: () => clock.t, cooldownUntil: () => 0 })
    const ghList = (light) => async (repo) => {
      calls.list.push({ repo, light })
      if (gh) return gh(repo, light)
      return [pr(repo, 99, { title: 'from gh' })]
    }
    const boardFetch = async (repo) => { calls.board += 1; return board(42) }
    const reads = createGithubReads({ githubState: state, feed: local, ghList, now: () => clock.t })
    let previous = null
    const list = async (opts = {}) => {
      const got = await readOpenPrsList({ repos: [A, B], reads, previous, ...opts, now: () => clock.t })
      previous = got.status
      return got
    }
    return { reads, state, calls, clock, list, boardFetch, local, feedPath }
  }

  it('feed fresh: zero direct PR list calls and status shows from: local', async () => {
    const r = rigLocal()
    const got = await r.list()
    expect(got.prs.map((p) => p.number).sort()).toEqual([1, 2, 7])
    expect(r.calls.list).toEqual([])
    expect(got.status.source).toMatchObject({ from: 'local', state: 'fresh' })
  })

  it('feed stale (past 5 min): falls back to direct gh read and labels it', async () => {
    const r = rigLocal({ feed: feedAt(T, { alive: T - 6 * MIN }) })
    r.clock.t += 6 * MIN
    const got = await r.list()
    expect(r.calls.list.map((c) => c.repo).sort()).toEqual([A, B].sort())
    expect(got.status.source).toMatchObject({ from: 'local', state: 'stale' })
    // When falling back to direct gh with a stale local feed and no errors, prFetchBanner shows info tone
    const b = prFetchBanner(got.status, r.clock.t)
    expect(b.tone).toBe('info')
    expect(b.text).toMatch(/read from GitHub directly/)
  })

  it('feed missing: falls back to direct gh and says so (info tone when fallback succeeds)', async () => {
    const r = rigLocal({ feed: feedAt(T) })
    // Simulate missing feed by using a non-existent path
    const reads = createGithubReads({ githubState: r.state, feed: createFeedSource({ path: '/nonexistent', staleMs: 5 * MIN, from: 'local', now: () => r.clock.t }), ghList: (light) => async (repo) => [pr(repo, 99)], now: () => r.clock.t })
    const got = await readOpenPrsList({ repos: [A, B], reads, now: () => r.clock.t })
    expect(got.status.source).toMatchObject({ from: 'local', state: 'missing' })
    const b = prFetchBanner(got.status, r.clock.t)
    expect(b.tone).toBe('info')
    expect(b.text).toMatch(/unavailable.*read from GitHub directly/)
  })
})
