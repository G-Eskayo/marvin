import { describe, it, expect } from 'vitest'
import { mkdtempSync, readFileSync, statSync, writeFileSync, readdirSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { createGithubFeedWriter, atomicWrite } from '../webhook-server/github_feed_writer.js'
import { createFeedSource } from '../electron/main/github_feed.js'
import { createChangeDetector, startChangeWatch } from '../webhook-server/gh_watch.js'

const REPO = 'G-Eskayo/marvin'
const pr = (n, extra = {}) => ({ number: n, title: `PR ${n}`, url: `https://github.com/${REPO}/pull/${n}`, isDraft: false, body: 'b', files: [], baseRefName: 'main', headRefName: `h${n}`, headRefOid: `sha${n}`, mergeable: 'MERGEABLE', statusCheckRollup: [], ...extra })

function fakeGh({ prs = [pr(1)], issues = [{ number: 9, labels: [] }], fail = null } = {}) {
  const calls = []
  const gh = async (args) => {
    calls.push(args.join(' '))
    if (fail && fail(args)) throw new Error('gh: HTTP 502 from GitHub')
    if (args[0] === 'pr' && args[1] === 'list') return JSON.stringify(prs)
    if (args[0] === 'issue' && args[1] === 'list') return JSON.stringify(args.includes('closed') ? [] : issues)
    throw new Error(`unexpected gh ${args.join(' ')}`)
  }
  return { gh, calls }
}

function setup(opts = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'gh-feed-w-'))
  const path = join(dir, 'github-feed.json')
  let t = 1_800_000_000_000
  const g = fakeGh(opts)
  const logs = []
  const w = createGithubFeedWriter({ path, repos: () => opts.repos || [REPO], gh: g.gh, host: 'mac-mini-1', now: () => t, log: (m) => logs.push(m) })
  return { dir, path, w, g, logs, tick: (ms) => { t += ms }, now: () => t }
}

describe('github feed writer (the Mini side of marvin#954)', () => {
  it('one refresh writes what the box MR list and board read, and the box reads it back unchanged', async () => {
    const s = setup()
    await s.w.refresh(REPO)
    const src = createFeedSource({ path: s.path, now: s.now })
    expect(src.openPrs(REPO)).toEqual([pr(1)])
    expect(src.board(REPO).issues).toEqual([{ number: 9, labels: [] }])
    expect(src.board(REPO).prs).toEqual([{ number: 1, title: 'PR 1', url: `https://github.com/${REPO}/pull/1`, isDraft: false, body: 'b', files: [], state: 'OPEN' }])
    // one open and one merged pr list call: the board's PR list came from the open list
    expect(s.g.calls.filter((c) => c.startsWith('pr list'))).toHaveLength(2)
  })

  it('the file is private (600) and holds only gh output: no token, even one in the environment', async () => {
    process.env.GH_TOKEN_TEST_CANARY = 'ghp_canary_should_never_appear'
    const s = setup()
    await s.w.refresh(REPO)
    expect(statSync(s.path).mode & 0o777).toBe(0o600)
    expect(readFileSync(s.path, 'utf-8')).not.toMatch(/ghp_|github_pat_|canary/)
    delete process.env.GH_TOKEN_TEST_CANARY
  })

  it('GitHub down: the last good entry is kept, alive_at stops, and it says why once in its log', async () => {
    const s = setup()
    await s.w.refresh(REPO)
    const before = JSON.parse(readFileSync(s.path, 'utf-8'))
    s.tick(5 * 60_000)
    s.g.calls.length = 0
    const s2 = { ...s }
    const failing = createGithubFeedWriter({ path: s.path, repos: () => [REPO], gh: fakeGh({ fail: () => true }).gh, now: s2.now, log: (m) => s.logs.push(m) })
    await failing.refresh(REPO)
    const after = JSON.parse(readFileSync(s.path, 'utf-8'))
    expect(after.repos[REPO]).toEqual(before.repos[REPO])
    expect(after.alive_at).toBe(before.alive_at)
    expect(s.logs.at(-1)).toMatch(/could not read G-Eskayo\/marvin: gh: HTTP 502/)
  })

  it('a burst of change pings costs one running read plus one queued, not one each', async () => {
    const s = setup()
    await Promise.all([s.w.refresh(REPO), s.w.refresh(REPO), s.w.refresh(REPO), s.w.refresh(REPO)])
    // each read now fetches both open and merged PRs: one running (2 calls) plus one queued (2 calls)
    expect(s.g.calls.filter((c) => c.startsWith('pr list'))).toHaveLength(4)
  })

  it('a check change re-reads only the open PR list (no merged); a queued full read reads merged, board, and issues', async () => {
    const s = setup()
    await s.w.refresh(REPO, { prsOnly: true })
    expect(s.g.calls.filter((c) => c.startsWith('pr list'))).toHaveLength(1)
    expect(s.g.calls[0]).toMatch(/--state open/)
    s.g.calls.length = 0
    await Promise.all([s.w.refresh(REPO, { prsOnly: true }), s.w.refresh(REPO)])
    // prsOnly call: 1 open pr list; full call: 1 open pr list + 1 merged pr list + 1 board (issues)
    expect(s.g.calls.filter((c) => c.startsWith('pr list'))).toHaveLength(3)
    expect(s.g.calls.filter((c) => c.includes('--state merged'))).toHaveLength(1)
    expect(s.g.calls.some((c) => c.startsWith('issue list'))).toBe(true)
  })

  it('a repo outside the registry is never read, and a repo dropped from it leaves the feed', async () => {
    let repos = [REPO, 'G-Eskayo/other']
    const dir = mkdtempSync(join(tmpdir(), 'gh-feed-w-'))
    const path = join(dir, 'f.json')
    const g = fakeGh()
    const w = createGithubFeedWriter({ path, repos: () => repos, gh: g.gh, log: () => {} })
    expect(await w.refresh('evil/repo')).toBe(false)
    expect(g.calls).toHaveLength(0)
    await w.refreshAll()
    expect(Object.keys(JSON.parse(readFileSync(path, 'utf-8')).repos).sort()).toEqual(['G-Eskayo/marvin', 'G-Eskayo/other'])
    repos = [REPO]
    await w.refresh(REPO)
    expect(Object.keys(JSON.parse(readFileSync(path, 'utf-8')).repos)).toEqual([REPO])
  })

  it('alive: written at most once a minute, and never for a round where GitHub answered nothing', async () => {
    const s = setup()
    expect(s.w.alive(0)).toBe(false)
    expect(s.w.alive(1)).toBe(true)
    s.tick(30_000)
    expect(s.w.alive(1)).toBe(false)
    s.tick(31_000)
    expect(s.w.alive(1)).toBe(true)
    expect(JSON.parse(readFileSync(s.path, 'utf-8')).alive_at).toBe(s.now())
  })

  it('starts from a corrupt previous feed without crashing, and replaces it', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'gh-feed-w-'))
    const path = join(dir, 'f.json')
    writeFileSync(path, '{"repos": [trunc')
    const w = createGithubFeedWriter({ path, repos: () => [REPO], gh: fakeGh().gh, log: () => {} })
    await w.refresh(REPO)
    expect(JSON.parse(readFileSync(path, 'utf-8')).repos[REPO].prs.value).toHaveLength(1)
  })

  it('pendingHeads: only the feed PRs whose checks are still running', async () => {
    const s = setup({ prs: [pr(1, { statusCheckRollup: [{ __typename: 'CheckRun', name: 'ci', status: 'IN_PROGRESS', conclusion: null }] }), pr(2)] })
    await s.w.refresh(REPO)
    expect(s.w.pendingHeads().map((h) => h.sha)).toEqual(['sha1'])
  })

  it('atomicWrite leaves no temp file behind', () => {
    const dir = mkdtempSync(join(tmpdir(), 'gh-feed-w-'))
    atomicWrite(join(dir, 'a.json'), '{}')
    expect(readdirSync(dir)).toEqual(['a.json'])
  })

  it('merged PR fetch failure keeps the last good merged list and continues', async () => {
    const s = setup()
    // First refresh succeeds
    await s.w.refresh(REPO)
    const before = JSON.parse(readFileSync(s.path, 'utf-8'))
    expect(before.repos[REPO].merged_prs.value).toHaveLength(1)
    expect(before.repos[REPO].merged_prs.at).toBeGreaterThan(0)
    const beforeMergedAt = before.repos[REPO].merged_prs.at
    s.tick(5000)  // advance time for next refresh
    s.g.calls.length = 0
    // Second refresh: open PR list works, merged fails; use same writer and time
    const { gh: failingGh, calls } = fakeGh({
      prs: [pr(1)],
      fail: (args) => args.includes('--state') && args.includes('merged')
    })
    const failMerged = createGithubFeedWriter({
      path: s.path,
      repos: () => [REPO],
      gh: failingGh,
      now: s.now,
      log: (m) => s.logs.push(m)
    })
    await failMerged.refresh(REPO)
    const after = JSON.parse(readFileSync(s.path, 'utf-8'))
    // Open PRs refreshed
    expect(after.repos[REPO].prs.at).toBeGreaterThan(before.repos[REPO].prs.at)
    // Merged list is kept from before (not set to placeholder)
    expect(after.repos[REPO].merged_prs.at).toBe(beforeMergedAt)
    expect(after.repos[REPO].merged_prs.value).toEqual(before.repos[REPO].merged_prs.value)
    // ...and says the fetch failed, so the reader falls back rather than judging the list by its age (review finding)
    expect(after.repos[REPO].merged_prs.error).toMatch(/HTTP 502/)
    expect(after.repos[REPO].merged_prs.error_at).toBe(s.now())
    expect(s.logs.at(-1)).toMatch(/could not read merged PRs/)
    // the next good read clears the marker
    s.tick(5000)
    await s.w.refresh(REPO)
    const healed = JSON.parse(readFileSync(s.path, 'utf-8')).repos[REPO].merged_prs
    expect(healed.error).toBeUndefined()
    expect(healed.error_at).toBeUndefined()
    expect(healed.at).toBe(s.now())
  })

  it('a merged PR carries only what ticket evidence reads: number, branch, and the work claims in its body', async () => {
    const long = 'Long description. '.repeat(2000)
    const body = `${long}\nCloses #12 and fixes: #13. Implemented by #9 (a mention, not a claim).\nRefs #140, Addresses #7x`
    const s = setup({ prs: [pr(5, { body, headRefName: 'pipeline/g-eskayo/marvin#12' })] })
    await s.w.refresh(REPO)
    const merged = JSON.parse(readFileSync(s.path, 'utf-8')).repos[REPO].merged_prs.value
    expect(merged).toEqual([{ number: 5, headRefName: 'pipeline/g-eskayo/marvin#12', body: 'Closes #12\nfixes: #13\nRefs #140\nAddresses #7' }])
    expect(JSON.stringify(merged).length).toBeLessThan(200)
  })

  it('merged PR fetch uses minimal fields (number,body,headRefName)', async () => {
    const s = setup()
    s.g.calls.length = 0
    await s.w.refresh(REPO)
    const mergedCalls = s.g.calls.filter((c) => c.includes('--state merged'))
    expect(mergedCalls).toHaveLength(1)
    expect(mergedCalls[0]).toMatch(/number,body,headRefName/)
    // Verify it doesn't include the heavy fields
    expect(mergedCalls[0]).not.toMatch(/files|statusCheckRollup|mergeable/)
  })

  it('merged PR fetch failure on first read records the failure and no list', async () => {
    // Test the specific case: no prior merged_prs, merge fetch fails -> leave it unset
    const dir = mkdtempSync(join(tmpdir(), 'gh-feed-w-'))
    const path = join(dir, 'github-feed.json')
    const { gh: failingGh } = fakeGh({
      prs: [pr(1)],
      fail: (args) => args.includes('--state') && args.includes('merged')
    })
    const logs = []
    const w = createGithubFeedWriter({
      path,
      repos: () => [REPO],
      gh: failingGh,
      host: 'mac-mini-1',
      now: () => 1_800_000_000_000,
      log: (m) => logs.push(m)
    })
    await w.refresh(REPO)
    const result = JSON.parse(readFileSync(path, 'utf-8'))
    // no list to keep on a first read: only the failure, so the reader falls back to a direct read
    expect(result.repos[REPO].merged_prs.value).toBeUndefined()
    expect(result.repos[REPO].merged_prs.error).toMatch(/HTTP 502/)
    // But open prs should be set normally
    expect(result.repos[REPO].prs.value).toHaveLength(1)
  })
})

describe('change watch: how many repos GitHub answered, for alive_at', () => {
  it('counts 200s and 304s, not errors or throws', async () => {
    const codes = { 'o/a': 304, 'o/b': 500 }
    const d = createChangeDetector({ probe: async (repo) => { if (repo === 'o/c') throw new Error('offline'); return { status: codes[repo] } }, onChange: () => {} })
    expect(await d.tick(['o/a', 'o/b', 'o/c'])).toBe(1)
  })
  it('onTick gets the count, and a throwing onTick does not stop the watch', async () => {
    const seen = []
    let run
    startChangeWatch({ getRepos: () => ['o/a'], probe: async () => ({ status: 304 }), ping: () => {}, setIntervalFn: (fn) => { run = fn }, onTick: (n) => { seen.push(n); throw new Error('listener broke') } })
    await new Promise((r) => setTimeout(r, 0))
    await run()
    expect(seen).toEqual([1, 1])
  })
})
