import { describe, it, expect } from 'vitest'
import { mkdtempSync, writeFileSync, utimesSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { isPullOnlyNode, readFeed, feedAge, feedStatus, createFeedSource, createRemoteFeedSource, feedOnlyGh, FeedError, STALE_MS, FALLBACK_STALE_MS } from '../electron/main/github_feed.js'
import { plainCause, prFetchBanner } from '../src/lib/pr_fetch_status.js'

const MIN = 60_000
const REPO = 'G-Eskayo/marvin'

function feedFile(content, { mtimeMs } = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'gh-feed-'))
  const p = join(dir, 'github-feed.json')
  writeFileSync(p, typeof content === 'string' ? content : JSON.stringify(content))
  if (mtimeMs) utimesSync(p, mtimeMs / 1000, mtimeMs / 1000)
  return p
}

const pr = (n, extra = {}) => ({ number: n, title: `PR ${n}`, url: `https://github.com/${REPO}/pull/${n}`, body: 'b', files: [], headRefOid: 'abc', ...extra })
const goodFeed = (now, extra = {}) => ({
  version: 1,
  host: 'mac-mini-1',
  alive_at: now - MIN,
  repos: { [REPO]: { prs: { at: now - 30 * MIN, value: [pr(1), pr(2)] }, board: { at: now - 30 * MIN, value: { issues: [{ number: 5 }], prs: [], holdComments: {} } } } },
  ...extra
})

describe('isPullOnlyNode: the same rule as machine_profile.pull_only()', () => {
  const registry = {
    'mac-mini-1': { os: 'macos' },
    'mac-mini-2012': { os: 'linux' },
    'old-mac': {}
  }
  it('a registered device that takes no general work is pull-only', () => {
    expect(isPullOnlyNode({ deviceId: 'mac-mini-2012', registry, platform: 'linux', env: {} })).toBe(true)
  })
  it('a full node is not, and an entry predating `os` defaults to macos', () => {
    expect(isPullOnlyNode({ deviceId: 'mac-mini-1', registry, platform: 'darwin', env: {} })).toBe(false)
    expect(isPullOnlyNode({ deviceId: 'old-mac', registry, platform: 'darwin', env: {} })).toBe(false)
  })
  it('an unknown Linux machine is never trusted as a full node; an unknown Mac is', () => {
    expect(isPullOnlyNode({ deviceId: null, registry, platform: 'linux', env: {} })).toBe(true)
    expect(isPullOnlyNode({ deviceId: null, registry, platform: 'darwin', env: {} })).toBe(false)
  })
  it('a non-boolean pull_only is ignored and falls back to os, and MARVIN_PULL_ONLY overrides both ways', () => {
    expect(isPullOnlyNode({ deviceId: 'x', registry: { x: { pull_only: 'maybe', os: 'linux' } }, platform: 'darwin', env: {} })).toBe(true)
    expect(isPullOnlyNode({ deviceId: 'mac-mini-1', registry, platform: 'darwin', env: { MARVIN_PULL_ONLY: '1' } })).toBe(true)
    expect(isPullOnlyNode({ deviceId: null, registry, platform: 'linux', env: { MARVIN_PULL_ONLY: '0' } })).toBe(false)
  })
})

describe('readFeed: a broken copy is reported, never thrown', () => {
  it('missing, empty, truncated, not JSON and wrong-shaped files all come back as no feed', () => {
    expect(readFeed('/nonexistent/github-feed.json').problem).toBe('missing')
    for (const bad of ['', '{"version":1,"repos":{', 'null', '[]', '{"repos":[]}', '"text"']) {
      const got = readFeed(feedFile(bad))
      expect(got.feed).toBeNull()
      expect(got.problem).toBe('unreadable')
    }
  })
})

describe('feedStatus: how old the box view is, and when the Mini stopped answering', () => {
  const now = 1_800_000_000_000
  it('fresh: the older of the copy and the Mini last look', () => {
    const s = feedStatus({ feed: goodFeed(now), copiedAt: now - 2 * MIN }, now)
    expect(s.state).toBe('fresh')
    expect(s.text).toBe('Read from the Mini, 2 min ago.')
  })
  it('the copy is current but the Mini stopped looking at GitHub (its watch died): stale, with the age', () => {
    const s = feedStatus({ feed: goodFeed(now, { alive_at: now - 3 * 60 * MIN }), copiedAt: now - MIN }, now)
    expect(s.state).toBe('stale')
    expect(s.text).toBe("The Mini isn't answering: GitHub data last read from it 3 h ago.")
  })
  it('the Mini is fine but the copy stopped (box timer, network): stale too', () => {
    expect(feedStatus({ feed: goodFeed(now), copiedAt: now - STALE_MS - MIN }, now).state).toBe('stale')
  })
  it('clock skew: a Mini clock ahead of the box never gives a negative age', () => {
    const got = { feed: goodFeed(now, { alive_at: now + 5 * MIN }), copiedAt: now + 1000 }
    expect(feedAge(got, now)).toBe(0)
    expect(feedStatus(got, now).text).toBe('Read from the Mini, just now.')
  })
  it('an expiry-style date in the past or a junk alive_at is not taken as fresh', () => {
    expect(feedStatus({ feed: goodFeed(now, { alive_at: 0 }), copiedAt: null }, now).state).toBe('stale')
    expect(feedStatus({ feed: goodFeed(now, { alive_at: 'soon' }), copiedAt: null }, now).state).toBe('stale')
  })
  it('no feed at all says so plainly', () => {
    expect(feedStatus({ feed: null }, now).text).toMatch(/^The Mini isn't answering/)
  })
  it('none of these lines read as "sign in again" to the MR banner', () => {
    for (const text of [
      feedStatus({ feed: null }, now).text,
      feedStatus({ feed: goodFeed(now, { alive_at: 0 }) }, now).text,
      new FeedError(`${REPO} isn't in the Mini's GitHub feed yet.`).message
    ]) {
      expect(plainCause(text)).not.toMatch(/sign-in/)
      expect(text).not.toMatch(/log ?in|auth|token|credential/i)
    }
  })
})

describe('createFeedSource: the box answers the MR list and boards from the copy', () => {
  const now = 1_800_000_000_000
  it('serves the full list and the light cut of it, and the board', () => {
    const src = createFeedSource({ path: feedFile(goodFeed(now), { mtimeMs: now - MIN }), now: () => now })
    expect(src.openPrs(REPO).map((p) => p.number)).toEqual([1, 2])
    expect(src.openPrs(REPO, { light: true })[0]).toEqual({ number: 1, title: 'PR 1', url: `https://github.com/${REPO}/pull/1` })
    expect(src.board(REPO).issues).toEqual([{ number: 5 }])
    expect(src.readAt(REPO)).toBe(now - 30 * MIN)
    expect(src.status().state).toBe('fresh')
  })
  it('a repo the Mini does not carry fails alone, with a FeedError naming it', () => {
    const src = createFeedSource({ path: feedFile(goodFeed(now)), now: () => now })
    expect(() => src.openPrs('G-Eskayo/other')).toThrow(FeedError)
    expect(() => src.openPrs('G-Eskayo/other')).toThrow(/G-Eskayo\/other isn't in the Mini's GitHub feed/)
    expect(src.openPrs(REPO)).toHaveLength(2)
  })
  it('a wrong-shaped entry (prs not a list, board without issues) is a FeedError, not a crash downstream', () => {
    const f = goodFeed(now)
    f.repos[REPO].prs.value = { oops: 1 }
    f.repos[REPO].board.value = { prs: [] }
    const src = createFeedSource({ path: feedFile(f), now: () => now })
    expect(() => src.openPrs(REPO)).toThrow(FeedError)
    expect(() => src.board(REPO)).toThrow(FeedError)
  })
  it('a missing copy throws the "isn\'t answering" line, then picks the file up once it arrives', () => {
    const dir = mkdtempSync(join(tmpdir(), 'gh-feed-'))
    const p = join(dir, 'github-feed.json')
    const src = createFeedSource({ path: p, now: () => now })
    expect(() => src.openPrs(REPO)).toThrow(/The Mini isn't answering/)
    writeFileSync(p, JSON.stringify(goodFeed(now)))
    expect(src.openPrs(REPO)).toHaveLength(2)
    rmSync(p)
    expect(() => src.openPrs(REPO)).toThrow(FeedError)
  })
  it('re-reads only when the copy changes (mtime), so the 2-minute status dot costs one stat', () => {
    let reads = 0
    let m = 1
    const text = JSON.stringify(goodFeed(now))
    const src = createFeedSource({ path: '/x', now: () => now, read: () => { reads += 1; return text }, mtime: () => m })
    src.openPrs(REPO); src.openPrs(REPO); src.board(REPO)
    expect(reads).toBe(1)
    m = 2
    src.openPrs(REPO)
    expect(reads).toBe(2)
  })
  it('new staleMs and from params default correctly and are reflected in status', () => {
    const src = createFeedSource({ path: feedFile(goodFeed(now), { mtimeMs: now - MIN }), now: () => now })
    expect(src.status()).toMatchObject({ from: 'mini', state: 'fresh' })
    const src2 = createFeedSource({ path: feedFile(goodFeed(now), { mtimeMs: now - MIN }), now: () => now, staleMs: 2 * MIN, from: 'local' })
    expect(src2.status()).toMatchObject({ from: 'local', state: 'fresh' })
  })
  it('load and refresh are no-ops on the local feed source', async () => {
    const src = createFeedSource({ path: feedFile(goodFeed(now)), now: () => now })
    await expect(src.load()).resolves.toBeUndefined()
    expect(() => src.refresh()).not.toThrow()
    expect(src.openPrs(REPO)).toHaveLength(2)
  })
  it('custom staleMs changes when status transitions to stale', () => {
    const src = createFeedSource({ path: feedFile(goodFeed(now), { mtimeMs: now - 90_000 }), now: () => now, staleMs: 2 * MIN })
    expect(src.status().state).toBe('fresh')
    const src2 = createFeedSource({ path: feedFile(goodFeed(now), { mtimeMs: now - 90_000 }), now: () => now, staleMs: 60_000 })
    expect(src2.status().state).toBe('stale')
  })
})

describe('feedOnlyGh and the MR banner on the box', () => {
  it('anything the feed does not carry is refused plainly, with no login wording', async () => {
    await expect(feedOnlyGh(['issue', 'view', '5'])).rejects.toThrow(FeedError)
    await expect(feedOnlyGh(['pr', 'merge', 'x'])).rejects.toThrow(/reads GitHub only through the Mini \(asked: gh pr merge\)/)
    await expect(feedOnlyGh([])).rejects.not.toThrow(/auth|log ?in/i)
  })
  it('a fresh feed shows a quiet "Read from the Mini" line, a stale one an amber banner with the age', () => {
    const now = 1_800_000_000_000
    const fresh = prFetchBanner({ errors: [], projects: 1, lastGoodAt: now, source: { from: 'mini', state: 'fresh', text: 'Read from the Mini, 2 min ago.' } }, now)
    expect(fresh).toEqual({ tone: 'info', text: 'Read from the Mini, 2 min ago.' })
    const stale = prFetchBanner({ errors: [], projects: 1, lastGoodAt: now, source: { from: 'mini', state: 'stale', text: "The Mini isn't answering: GitHub data last read from it 3 h ago." } }, now)
    expect(stale.tone).toBe('amber')
    expect(stale.text).toMatch(/^The Mini isn't answering/)
    const missing = prFetchBanner({ errors: [{ repo: REPO, message: "The Mini isn't answering: no GitHub data from it yet on this machine." }], projects: 1, lastGoodAt: null, source: { from: 'mini', state: 'missing', text: "The Mini isn't answering: no GitHub data from it yet on this machine." } }, now)
    expect(missing.tone).toBe('red')
    expect(missing.text).not.toMatch(/sign-in|reach GitHub/)
  })
  it('a Mac (no source) keeps the old banner exactly', () => {
    expect(prFetchBanner({ errors: [], projects: 2 })).toBeNull()
    expect(prFetchBanner({ errors: [{ repo: 'o/a', message: 'HTTP 401' }, { repo: 'o/b', message: 'HTTP 401' }], projects: 2, lastGoodAt: null }).text).toMatch(/sign-in expired/)
  })
})

describe('readNetworkRegistry', () => {
  it('missing or corrupt registry is {} (and an unknown Linux box then reads as pull-only)', async () => {
    const { readNetworkRegistry } = await import('../electron/main/github_feed.js')
    expect(readNetworkRegistry('/nonexistent.json')).toEqual({})
    expect(readNetworkRegistry(feedFile('{"devices": [oops'))).toEqual({})
    expect(readNetworkRegistry(feedFile({ devices: { a: { accepts: ['test'] } } }))).toEqual({ a: { accepts: ['test'] } })
    expect(isPullOnlyNode({ deviceId: null, registry: readNetworkRegistry('/nonexistent.json'), platform: 'linux', env: {} })).toBe(true)
  })
})

describe('the box never acts on the PRs it shows (marvin#954)', () => {
  it('Approve, Deny and send-back refuse on a pull-only node, in plain words', async () => {
    const { assertActsHere, canMergeHere } = await import('../electron/main/github_feed.js')
    expect(() => assertActsHere(true)).toThrow(/happen on a Mac/)
    try { assertActsHere(true) } catch (e) { expect(e.code).toBe('PULL_ONLY') }
    expect(() => assertActsHere(false)).not.toThrow()
    expect(canMergeHere(true, true)).toBe(false)
    expect(canMergeHere(false, true)).toBe(true)
    expect(canMergeHere(false, false)).toBe(false)
  })
  it('index.js wires the guard into every acting MR handler', async () => {
    const { readFileSync } = await import('fs')
    const src = readFileSync(new URL('../electron/main/index.js', import.meta.url), 'utf-8')
    for (const h of ['mr:deny', 'mr:sendBackForOptions', 'mr:clearSentBack']) {
      const at = src.indexOf(`ipcMain.handle('${h}'`)
      expect(at).toBeGreaterThan(-1)
      expect(src.slice(at, at + 200)).toMatch(/assertActsHere\(\)/)
    }
    expect(src).toMatch(/const assertMergeable = \(url\) => \{\n\s+assertActsHere\(\)/)
    expect((src.match(/canMerge: \(repo\) => canMergeHere\(pullOnly,/g) || []).length).toBe(2)
  })
})

describe('box cards say why there is no Approve', () => {
  it('every PR on a pull-only node carries the reason; a Mac list is untouched', async () => {
    const { withReadOnlyReason, PULL_ONLY_CARD } = await import('../electron/main/github_feed.js')
    const prs = [{ number: 1 }, { number: 2 }]
    expect(withReadOnlyReason(prs, true).every((p) => p.readOnlyReason === PULL_ONLY_CARD)).toBe(true)
    expect(withReadOnlyReason(prs, false)).toBe(prs)
    expect(withReadOnlyReason(null, true)).toBeNull()
  })
  it('the stack safety net (which edits PRs) never runs on the box', async () => {
    const { readFileSync } = await import('fs')
    const src = readFileSync(new URL('../electron/main/index.js', import.meta.url), 'utf-8')
    expect(src).toMatch(/if \(!fixturePrs && !pullOnly\) listOpenPrs\(\{ background: true \}\)\.then\(\(prs\) => stackRetarget\.check\(prs\)\)/)
  })
})

describe('createRemoteFeedSource: the laptop reads the Mini\'s feed over GET /copy/github-feed', () => {
  const T = 1_800_000_000_000
  const source = (fetchCopy, clock = { t: T }, opts = {}) => createRemoteFeedSource({ host: 'mini', fetchCopy, now: () => clock.t, ...opts })

  it('every accessor is synchronous once loaded: readAt is a number, never a Promise (review finding: NaN checkedAt)', async () => {
    const src = source(async () => goodFeed(T))
    await src.load()
    const at = src.readAt(REPO)
    expect(at).toBe(T - 30 * MIN)
    expect(at).not.toBeInstanceOf(Promise)
    expect(Math.max(at || 0, 0)).toBe(T - 30 * MIN)
    expect(src.openPrs(REPO)).toHaveLength(2)
    expect(src.board(REPO).issues).toEqual([{ number: 5 }])
    expect(src.status()).not.toBeInstanceOf(Promise)
    // structured-clone safe, as IPC needs
    expect(() => structuredClone({ at, prs: src.openPrs(REPO), status: src.status() })).not.toThrow()
  })
  it('status says it is the peer feed, with the data time on the Mini (alive_at), and uses the 5-minute threshold', async () => {
    const clock = { t: T }
    const src = source(async () => goodFeed(T), clock, { cacheMs: 10 * MIN })
    await src.load()
    expect(src.status()).toMatchObject({ from: 'peer', state: 'fresh', dataAt: T - MIN })
    clock.t = T + 3 * MIN // alive_at now 4 min old
    expect(src.status().state).toBe('fresh')
    clock.t = T + 5 * MIN // 6 min old: past FALLBACK_STALE_MS, though STALE_MS (10) would still call it fresh
    expect(FALLBACK_STALE_MS).toBe(5 * MIN)
    expect(src.status().state).toBe('stale')
  })
  it('one GET per cacheMs however many reads, and concurrent cold loads share one GET', async () => {
    let gets = 0
    let release
    const gate = new Promise((r) => { release = r })
    const clock = { t: T }
    const src = source(async () => { gets += 1; await gate; return goodFeed(clock.t) }, clock, { cacheMs: MIN })
    const loads = [src.load(), src.load(), src.load()]
    release()
    await Promise.all(loads)
    expect(gets).toBe(1)
    for (let i = 0; i < 20; i += 1) await src.load()
    expect(gets).toBe(1)
    clock.t += MIN + 1
    await src.load()
    expect(gets).toBe(2)
  })
  it('refresh() makes the next load fetch again inside the cache window', async () => {
    let gets = 0
    const src = source(async () => { gets += 1; return goodFeed(T) })
    await src.load()
    src.refresh()
    await src.load()
    expect(gets).toBe(2)
  })
  it('the Mini unreachable (null, throw) keeps the last good copy, which then ages into stale; never throws', async () => {
    const clock = { t: T }
    let answer = async () => goodFeed(T)
    const src = source(() => answer(), clock, { cacheMs: MIN })
    await src.load()
    answer = async () => null
    clock.t += 2 * MIN
    await expect(src.load()).resolves.toBeUndefined()
    expect(src.openPrs(REPO)).toHaveLength(2)
    answer = async () => { throw new Error('ECONNREFUSED') }
    clock.t += 5 * MIN
    await expect(src.load()).resolves.toBeUndefined()
    expect(src.status().state).toBe('stale')
  })
  it('nothing yet (fresh install, Mini down): status missing, accessors throw FeedError, readAt null', async () => {
    const src = source(async () => null)
    await src.load()
    expect(src.status().state).toBe('missing')
    expect(() => src.openPrs(REPO)).toThrow(FeedError)
    expect(src.readAt(REPO)).toBeNull()
  })
  it('hostile replies are no feed: an array, a non-object repos, __proto__ keys, a wrong-shaped entry', async () => {
    for (const bad of [[], { repos: [] }, 'text', 42]) {
      const src = source(async () => bad)
      await src.load()
      expect(src.status().state).toBe('missing')
    }
    const src = source(async () => JSON.parse(`{"alive_at": ${T}, "repos": {"__proto__": {"prs": {"at": 1, "value": [1]}}, "${REPO}": {"prs": {"at": 1, "value": "nope"}}}}`))
    await src.load()
    expect(({}).prs).toBeUndefined()
    expect(() => src.openPrs(REPO)).toThrow(FeedError)
    expect(() => src.openPrs('__proto__')).toThrow(FeedError)
  })
  it('no host (the registry names no primary): load is a no-op and the feed is missing', async () => {
    let gets = 0
    const src = createRemoteFeedSource({ host: null, fetchCopy: async () => { gets += 1; return goodFeed(T) }, now: () => T })
    await src.load()
    expect(gets).toBe(0)
    expect(src.status().state).toBe('missing')
  })
})
