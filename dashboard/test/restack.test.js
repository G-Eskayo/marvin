import { describe, it, expect, vi } from 'vitest'
import { createRestacker, stackLayers } from '../webhook-server/restack.js'

// marvin#1680: a stacked PR (its base is another open PR's branch) follows that PR. When the base gets new commits,
// each PR on it is rebased onto the newest head, base first, and retested (merge.js rebaseAndRetest). A conflict goes
// to conflict repair. A base pushed again mid-restack starts it over on the newest head; nothing stale is pushed. A base
// closed unmerged closes its stacked PRs, with the reason, and returns their tickets to the queue. A merged base is the
// post-merge step's (post_merge_rebase.js), not this one's.
//
// GitHub and git are a small in-memory model: branches point at commits, commits know their parents, and the fake
// restack (standing in for rebaseAndRetest) makes a new commit on top of the base's current head.

const REPO = 'G-Eskayo/marvin'
const CLONE = '/clone'

function world() {
  const parents = new Map() // sha -> [parent shas]
  const refs = new Map() // branch -> sha
  let n = 0
  const mk = (from = []) => { const sha = `c${++n}`; parents.set(sha, from); return sha }
  const isAncestor = (a, b) => {
    const seen = new Set(); const todo = [b]
    while (todo.length) { const x = todo.pop(); if (x === a) return true; if (seen.has(x)) continue; seen.add(x); todo.push(...(parents.get(x) || [])) }
    return false
  }
  const root = mk()
  refs.set('main', root)
  const branch = (name, on) => { refs.set(name, mk([refs.get(on)])); return refs.get(name) }
  const push = (name) => { refs.set(name, mk([refs.get(name)])); return refs.get(name) }
  const rewrite = (name, on) => { refs.set(name, mk([refs.get(on)])); return refs.get(name) } // force-push, old commits gone
  return { parents, refs, mk, isAncestor, branch, push, rewrite }
}

const pr = (num, head, base, extra = {}) => ({ number: num, url: `https://github.com/${REPO}/pull/${num}`, headRefName: head, baseRefName: base,
  isCrossRepository: false, body: `Closes #${num + 1000}`, ...extra })

// An exec answering the gh and git calls the restacker makes. `closed` = PRs no longer open (state CLOSED or MERGED).
function fakeExec(w, { open, closed = [], labels = {}, calls = [] }) {
  const resolve = (ref) => (ref === 'HEAD' ? w.scratchHead : ref.startsWith('origin/') ? w.refs.get(ref.slice(7)) : ref)
  const exec = vi.fn(async (cmd, args, opts = {}) => {
    calls.push([cmd, ...args])
    if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'list') {
      if (args.includes('--head')) {
        const head = args[args.indexOf('--head') + 1]
        const all = [...open().map((p) => ({ ...p, state: 'OPEN' })), ...closed]
        return { stdout: JSON.stringify(all.filter((p) => p.headRefName === head)) }
      }
      return { stdout: JSON.stringify(open().map((p) => ({ ...p, headRefOid: w.refs.get(p.headRefName) }))) }
    }
    if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'close') return { stdout: '' }
    if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'view') return { stdout: JSON.stringify({ state: 'OPEN', labels: (labels[args[2]] || []).map((name) => ({ name })) }) }
    if (cmd === 'gh' && args[0] === 'issue') return { stdout: '' }
    if (cmd === 'git' && args[0] === 'fetch') { expect(opts.cwd).toBe(CLONE); return { stdout: '' } }
    if (cmd === 'git' && args[0] === 'rev-parse') return { stdout: `${resolve(args[1])}\n` }
    if (cmd === 'git' && args[0] === 'ls-remote') return { stdout: `${w.refs.get(args[2].replace('refs/heads/', ''))}\t${args[2]}\n` }
    if (cmd === 'git' && args[0] === 'merge-base' && args[1] === '--is-ancestor') {
      if (w.isAncestor(resolve(args[2]), resolve(args[3]))) return { stdout: '' }
      const e = new Error('not an ancestor'); e.code = 1; throw e
    }
    throw new Error(`unexpected ${cmd} ${args.join(' ')}`)
  })
  return exec
}

// The stand-in for merge.js's restack: the child gets a new commit on top of the base's current head, pushed unless
// stillCurrent says no. `script` lets a test do something mid-restack (push the base again, report a conflict).
function fakeRestack(w, script = () => null, whileTesting = () => {}) {
  return vi.fn(async (job) => {
    const forced = await script(job)
    if (forced) return forced
    // the scratch clone's result: the child's work on top of the base head as it is now
    w.scratchHead = w.mk([w.refs.get(job.parent), w.refs.get(job.head)])
    const result = w.scratchHead
    await whileTesting(job)
    if (job.stillCurrent && !(await job.stillCurrent('/scratch'))) return { ok: false, stale: true, reason: 'moved' }
    w.refs.set(job.head, result)
    return { ok: true }
  })
}

function make(w, { open, closed, labels, restack, repair = vi.fn(async () => ({ outcome: 'rebuild', reason: 'real conflict' })) }) {
  const calls = []
  const exec = fakeExec(w, { open, closed, labels, calls })
  const recordStageFn = vi.fn()
  const writeStatus = vi.fn()
  const restacker = createRestacker({ exec, where: async () => ({ clone: CLONE, base: 'main' }), restackBranch: restack, repair, recordStageFn, writeStatus, log: () => {} })
  return { restacker, exec, calls, recordStageFn, writeStatus, repair }
}

describe('stackLayers', () => {
  it('orders stacks base first, a three-deep stack included, and ignores PRs on main with nothing on top', () => {
    const prs = [pr(3, 'c', 'b'), pr(2, 'b', 'a'), pr(1, 'a', 'main'), pr(9, 'z', 'main'), pr(4, 'd', 'a')]
    const layers = stackLayers(prs, 'main')
    expect(layers.map((l) => [l.parent.number, l.children.map((c) => c.number)])).toEqual([[1, [2, 4]], [2, [3]]])
  })
  it('leaves out cross-repository PRs (a fork branch is not ours to push) and survives a cycle', () => {
    const prs = [pr(1, 'a', 'main'), pr(2, 'b', 'a', { isCrossRepository: true }), pr(5, 'x', 'y'), pr(6, 'y', 'x')]
    expect(stackLayers(prs, 'main')).toEqual([])
  })
})

describe('createRestacker: a push to a base PR (marvin#1680)', () => {
  it('nothing stacked: no restack, no git work', async () => {
    const w = world(); w.branch('a', 'main')
    const restack = fakeRestack(w)
    const { restacker, calls } = make(w, { open: () => [pr(1, 'a', 'main')], restack })
    expect(await restacker.check(REPO)).toEqual([])
    expect(restack).not.toHaveBeenCalled()
    expect(calls.filter((c) => c[0] === 'git')).toEqual([])
  })

  it('a stacked PR already on its base\'s newest head is left alone', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    const restack = fakeRestack(w)
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack })
    await restacker.check(REPO)
    expect(restack).not.toHaveBeenCalled()
  })

  it('a push to the base rebases each stacked PR onto it, base first, deepest last, in one pass', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.branch('c', 'b')
    w.push('a')
    const restack = fakeRestack(w)
    const { restacker } = make(w, { open: () => [pr(3, 'c', 'b'), pr(2, 'b', 'a'), pr(1, 'a', 'main')], restack })
    const entries = await restacker.check(REPO)
    expect(restack.mock.calls.map(([j]) => [j.head, j.parent])).toEqual([['b', 'a'], ['c', 'b']])
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('b'))).toBe(true)
    expect(w.isAncestor(w.refs.get('b'), w.refs.get('c'))).toBe(true)
    expect(entries.map((e) => [e.pr, e.state])).toEqual([[2, 'restacked'], [3, 'restacked']])
  })

  it('the deeper PR is rebased with `onto` = the middle PR\'s old head, so the middle\'s rewritten commits are not replayed', async () => {
    const w = world(); w.branch('a', 'main'); const oldB = w.branch('b', 'a'); w.branch('c', 'b')
    w.push('a')
    const restack = fakeRestack(w)
    const { restacker } = make(w, { open: () => [pr(2, 'b', 'a'), pr(1, 'a', 'main'), pr(3, 'c', 'b')], restack })
    await restacker.check(REPO)
    const cJob = restack.mock.calls.find(([j]) => j.head === 'c')[0]
    expect(cJob.onto).toBe(oldB)
  })

  it('a base force-pushed with history rewritten: the restack names the old head it last saw as `onto`', async () => {
    const w = world(); const oldA = w.branch('a', 'main'); w.branch('b', 'a')
    const restack = fakeRestack(w)
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack })
    await restacker.check(REPO) // in step: remembers a's head
    w.rewrite('a', 'main')
    await restacker.check(REPO)
    expect(restack).toHaveBeenCalledTimes(1)
    expect(restack.mock.calls[0][0]).toMatchObject({ head: 'b', parent: 'a', onto: oldA })
  })

  it('an `onto` the stacked PR does not contain is never passed (git would drop the wrong commits)', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'main') // b never contained a's commits
    const restack = fakeRestack(w)
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack })
    await restacker.check(REPO)
    expect(restack.mock.calls[0][0].onto).toBeNull()
  })

  it('a second push to the base mid-restack: the first result is not pushed and the restack starts over on the newest head', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    w.push('a')
    let pushedAgain = false
    const restack = fakeRestack(w, () => null, async () => { if (!pushedAgain) { pushedAgain = true; w.push('a') } })
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack })
    const entries = await restacker.check(REPO)
    expect(restack).toHaveBeenCalledTimes(2)
    expect(entries.map((e) => e.state)).toEqual(['restacked']) // the stale first try was not pushed
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('b'))).toBe(true) // on the NEWEST head
    const shas = w.parents.get(w.refs.get('b'))
    expect(shas[0]).toBe(w.refs.get('a'))
  })

  it('stillCurrent asks whether the scratch result contains the base branch\'s live head on GitHub', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.push('a')
    const answers = []
    const restack = vi.fn(async (job) => {
      w.scratchHead = w.mk([w.refs.get('a'), w.refs.get('b')])
      answers.push(await job.stillCurrent('/scratch'))
      w.push('a') // GitHub moves on: the same result is no longer current
      answers.push(await job.stillCurrent('/scratch'))
      return { ok: false, reason: 'tests failed' }
    })
    const { restacker, calls } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack })
    await restacker.check(REPO)
    expect(answers.slice(0, 2)).toEqual([true, false])
    expect(calls).toContainEqual(['git', 'ls-remote', 'origin', 'refs/heads/a'])
  })

  it('a ping while a restack runs restarts it after the current step (one run at a time per repo)', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.branch('d', 'a'); w.push('a')
    let release
    const gate = new Promise((r) => { release = r })
    let running = 0, max = 0
    const restack = fakeRestack(w, async () => { running++; max = Math.max(max, running); await gate; running--; return null })
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a'), pr(4, 'd', 'a')], restack })
    const first = restacker.check(REPO)
    await new Promise((r) => setTimeout(r, 5))
    w.push('a')
    const second = restacker.check(REPO)
    release()
    await Promise.all([first, second])
    expect(max).toBe(1)
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('b'))).toBe(true)
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('d'))).toBe(true)
  })

  it('a restack conflict goes to conflict repair with the base PR\'s branch as the base', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.push('a')
    const restack = fakeRestack(w, async () => ({ ok: false, conflict: true, reason: 'Rebase onto main failed' }))
    const repair = vi.fn(async () => ({ outcome: 'repaired', detail: 'both sides only added lines' }))
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack, repair })
    const entries = await restacker.check(REPO)
    expect(repair).toHaveBeenCalledWith(expect.objectContaining({ repo: REPO, head: 'b', base: 'a' }))
    expect(entries.map((e) => e.state)).toEqual(['repaired'])
  })

  it('a conflict repair cannot fix goes on the ticket\'s timeline and the PR is left as it was', async () => {
    const w = world(); w.branch('a', 'main'); const b = w.branch('b', 'a'); w.push('a')
    const restack = fakeRestack(w, async () => ({ ok: false, conflict: true, reason: 'Rebase onto main failed' }))
    const { restacker, recordStageFn } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack })
    const entries = await restacker.check(REPO)
    expect(entries[0]).toMatchObject({ pr: 2, state: 'conflict' })
    expect(w.refs.get('b')).toBe(b)
    expect(recordStageFn).toHaveBeenCalledWith(1002, 'gate', 'failed', expect.stringMatching(/RESTACK_CONFLICT.*PR #1/), { repo: REPO })
  })

  it('three deep, the middle conflicts: the top is not restacked (its base did not move)', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.branch('c', 'b'); w.push('a')
    const restack = fakeRestack(w, async (j) => (j.head === 'b' ? { ok: false, conflict: true, reason: 'x' } : null))
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a'), pr(3, 'c', 'b')], restack })
    const entries = await restacker.check(REPO)
    expect(restack.mock.calls.map(([j]) => j.head)).toEqual(['b'])
    expect(entries.map((e) => [e.pr, e.state])).toEqual([[2, 'conflict']])
  })

  it('a repair that lands while the base moved again starts the restack over', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.push('a')
    let first = true
    const restack = fakeRestack(w, async () => (first ? { ok: false, conflict: true, reason: 'x' } : null))
    const repair = vi.fn(async () => { first = false; w.refs.set('b', w.mk([w.refs.get('a'), w.refs.get('b')])); w.push('a'); return { outcome: 'repaired' } })
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a')], restack, repair })
    await restacker.check(REPO)
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('b'))).toBe(true)
    expect(restack).toHaveBeenCalledTimes(2)
  })

  it('low disk: the pass stops and waits (nothing half done); the next ping picks it up', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.branch('d', 'a'); w.push('a')
    let full = true
    const restack = fakeRestack(w, async () => (full ? { ok: false, disk: true, reason: 'No space left on device' } : null))
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a'), pr(4, 'd', 'a')], restack })
    const entries = await restacker.check(REPO)
    expect(restack).toHaveBeenCalledTimes(1)
    expect(entries.map((e) => e.state)).toEqual(['waiting'])
    full = false
    await restacker.check(REPO)
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('b'))).toBe(true)
    expect(w.isAncestor(w.refs.get('a'), w.refs.get('d'))).toBe(true)
  })

  it('the stacked PR\'s own branch moved (its build still pushing): the refused push is recorded, the others go on', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.branch('d', 'a'); w.push('a')
    const restack = fakeRestack(w, async (j) => { if (j.head === 'b') throw new Error('! [rejected] (stale info)'); return null })
    const { restacker } = make(w, { open: () => [pr(1, 'a', 'main'), pr(2, 'b', 'a'), pr(4, 'd', 'a')], restack })
    const entries = await restacker.check(REPO)
    expect(entries.map((e) => [e.pr, e.state])).toEqual([[2, 'failed'], [4, 'restacked']])
  })

  it('a GitHub listing failure is reported, never thrown', async () => {
    const w = world()
    const exec = vi.fn(async () => { throw new Error('HTTP 502') })
    const writeStatus = vi.fn()
    const r = createRestacker({ exec, where: async () => ({ clone: CLONE, base: 'main' }), restackBranch: vi.fn(), repair: vi.fn(), writeStatus, log: () => {} })
    const entries = await r.check(REPO)
    expect(entries[0]).toMatchObject({ state: 'error' })
    expect(entries[0].reason).toMatch(/502/)
  })

  it('a project the gate cannot work on (no clone here) is skipped quietly', async () => {
    const exec = vi.fn()
    const r = createRestacker({ exec, where: async () => { throw new Error('not set up for merging') }, restackBranch: vi.fn(), repair: vi.fn(), log: () => {} })
    expect(await r.check('G-Eskayo/other')).toEqual([])
    expect(exec).not.toHaveBeenCalled()
  })
})

describe('createRestacker: a base closed without merging (marvin#1680)', () => {
  it('closes each stacked PR with a comment naming why, and returns its ticket to the queue', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    const restack = fakeRestack(w)
    const { restacker, calls } = make(w, {
      open: () => [pr(2, 'b', 'a')],
      closed: [{ number: 1, url: `https://github.com/${REPO}/pull/1`, headRefName: 'a', state: 'CLOSED', mergedAt: null }],
      labels: { 1002: ['claimed:mac-mini', 'enhancement'] },
      restack
    })
    const entries = await restacker.check(REPO)
    const close = calls.find((c) => c[0] === 'gh' && c[1] === 'pr' && c[2] === 'close')
    expect(close[3]).toBe(`https://github.com/${REPO}/pull/2`)
    expect(close.join(' ')).toMatch(/PR #1.*closed without merging/)
    const edit = calls.find((c) => c[0] === 'gh' && c[1] === 'issue' && c[2] === 'edit')
    expect(edit).toEqual(expect.arrayContaining(['1002', '--repo', REPO, '--remove-label', 'claimed:mac-mini', '--add-label', 'needs-reengagement']))
    expect(calls.some((c) => c[1] === 'issue' && c[2] === 'comment' && c[3] === '1002')).toBe(true)
    expect(entries).toEqual([expect.objectContaining({ pr: 2, state: 'closed', ticket: 1002 })])
    expect(restack).not.toHaveBeenCalled()
  })

  it('a merged base is left to the post-merge step (it moves the stacked PRs onto main)', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    const { restacker, calls } = make(w, {
      open: () => [pr(2, 'b', 'a')],
      closed: [{ number: 1, headRefName: 'a', state: 'MERGED', mergedAt: '2026-12-10T00:00:00Z' }],
      restack: fakeRestack(w)
    })
    expect(await restacker.check(REPO)).toEqual([])
    expect(calls.some((c) => c[2] === 'close')).toBe(false)
  })

  it('a branch with no PR behind it at all is not a closed base: nothing is closed', async () => {
    const w = world(); w.branch('side', 'main'); w.branch('b', 'side')
    const { restacker, calls } = make(w, { open: () => [pr(2, 'b', 'side')], restack: fakeRestack(w) })
    await restacker.check(REPO)
    expect(calls.some((c) => c[2] === 'close')).toBe(false)
  })

  it('a branch whose old PR was closed but which has a newer PR merged or open is not closed', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    const { restacker, calls } = make(w, {
      open: () => [pr(2, 'b', 'a')],
      closed: [{ number: 1, headRefName: 'a', state: 'CLOSED', mergedAt: null }, { number: 7, headRefName: 'a', state: 'MERGED', mergedAt: 'x' }],
      restack: fakeRestack(w)
    })
    await restacker.check(REPO)
    expect(calls.some((c) => c[2] === 'close')).toBe(false)
  })

  it('a closed base three deep: the whole stack above it closes, each ticket requeued', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a'); w.branch('c', 'b')
    let open = [pr(2, 'b', 'a'), pr(3, 'c', 'b')]
    const closed = [{ number: 1, headRefName: 'a', state: 'CLOSED', mergedAt: null }]
    const { restacker, calls } = make(w, { open: () => open, closed, restack: fakeRestack(w) })
    // closing #2 on GitHub makes it closed in the model too
    const entries = await restacker.check(REPO)
    expect(entries.map((e) => [e.pr, e.state])).toEqual([[2, 'closed'], [3, 'closed']])
    expect(calls.filter((c) => c[2] === 'close').map((c) => c[3])).toEqual([`https://github.com/${REPO}/pull/2`, `https://github.com/${REPO}/pull/3`])
  })

  it('a stacked PR with no ticket is closed with the reason; nothing is requeued', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    const { restacker, calls } = make(w, {
      open: () => [pr(2, 'b', 'a', { body: 'hand-made' })],
      closed: [{ number: 1, headRefName: 'a', state: 'CLOSED', mergedAt: null }],
      restack: fakeRestack(w)
    })
    const entries = await restacker.check(REPO)
    expect(entries[0]).toMatchObject({ pr: 2, state: 'closed', ticket: null })
    expect(calls.some((c) => c[1] === 'issue')).toBe(false)
  })

  it('a ticket that is already closed is not reopened or relabelled', async () => {
    const w = world(); w.branch('a', 'main'); w.branch('b', 'a')
    const { restacker, exec, calls } = make(w, {
      open: () => [pr(2, 'b', 'a')],
      closed: [{ number: 1, headRefName: 'a', state: 'CLOSED', mergedAt: null }],
      restack: fakeRestack(w)
    })
    const orig = exec.getMockImplementation()
    exec.mockImplementation(async (cmd, args, opts) => (cmd === 'gh' && args[1] === 'view' && args[0] === 'issue'
      ? { stdout: JSON.stringify({ state: 'CLOSED', labels: [] }) } : orig(cmd, args, opts)))
    await restacker.check(REPO)
    expect(calls.some((c) => c[1] === 'issue' && c[2] === 'edit')).toBe(false)
  })
})

describe('wiring (marvin#1680)', () => {
  it('the webhook restacks on the GitHub change ping, through the gate\'s restack, repair and clone lookup', async () => {
    const { readFileSync } = await import('fs')
    const src = readFileSync(new URL('../webhook-server/index.js', import.meta.url), 'utf8')
    const ping = src.slice(src.indexOf('startChangeWatch({'))
    expect(ping).toMatch(/ping: onRepoChanged/)   // main (#1731): the change ping runs onRepoChanged, which restacks
    expect(src).toMatch(/restacker\?\.check\(repo\)/)
    expect(src).toMatch(/createRestacker\(\{[\s\S]*restackBranch,[\s\S]*repair: restackRepair/)
    expect(src).toMatch(/where: \(repo\) => restackWhere\(repo\)/)
  })
})

// After merging main (#1731 moved the change handler to module-level onRepoChanged), the restack must still run on
// every change ping, and from a name that handler can see (a const in the startup callback crashed every change).
describe('restack wiring in the merge server (#1680 x #1731)', () => {
  it('onRepoChanged starts a restack for the changed repo', async () => {
    const { readFileSync } = await import('fs')
    const pathMod = await import('path')
    const acorn = await import('acorn')
    const src = readFileSync(pathMod.resolve(import.meta.dirname, '..', 'webhook-server', 'index.js'), 'utf-8')
    const ast = acorn.parse(src, { ecmaVersion: 'latest', sourceType: 'module' })
    const fn = ast.body.find((s) => s.type === 'FunctionDeclaration' && s.id.name === 'onRepoChanged')
    expect(fn).toBeTruthy()
    const body = src.slice(fn.body.start, fn.body.end)
    expect(body).toMatch(/restacker\?\.check\(repo\)\.catch\(/)
    // after the support early-return: a support repo is not a code repo
    expect(body.indexOf('restacker')).toBeGreaterThan(body.indexOf('return'))
  })
})
