// marvin#1680: the gate's rebase, used to restack a stacked PR onto its base PR's newest head. Real git (a bare
// "origin" plus a clone), as merge.test.js does: what matters is what git actually does with a rewritten base. Only
// the test run is faked. Gate clones go to a temp root of their own, never the real $TMPDIR.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { execFile, execFileSync } from 'child_process'
import { promisify } from 'util'
import { mkdtempSync, rmSync, writeFileSync, mkdirSync, readdirSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { rebaseAndRetest, gateClones, restackBranch, restackRepair, restackWhere } from '../webhook-server/merge.js'

const realExec = promisify(execFile)
const sh = (cmd, args, cwd) => execFileSync(cmd, args, { cwd, encoding: 'utf-8' })
const roomy = async () => 100 * 1024 ** 3
const tight = async () => 1 * 1024 ** 3

let root, scratch, savedRoot
beforeEach(() => {
  root = mkdtempSync(path.join(tmpdir(), 'restack-rebase-test-'))
  scratch = path.join(root, 'T')
  mkdirSync(scratch)
  savedRoot = gateClones.root
  gateClones.root = () => scratch
})
afterEach(() => {
  gateClones.root = savedRoot
  gateClones.live.clear()
  rmSync(root, { recursive: true, force: true })
})

function commit(dir, file, text, msg) {
  writeFileSync(path.join(dir, file), text)
  sh('git', ['add', '.'], dir)
  sh('git', ['commit', '-q', '-m', msg], dir)
}
const remoteSha = (dir, ref) => { sh('git', ['fetch', '-q', 'origin', ref], dir); return sh('git', ['rev-parse', `origin/${ref}`], dir).trim() }
const filesOn = (dir, ref) => { sh('git', ['fetch', '-q', 'origin', ref], dir); return sh('git', ['ls-tree', '--name-only', `origin/${ref}`], dir).split('\n').filter(Boolean).sort() }
const logOn = (dir, ref) => sh('git', ['log', '--format=%s', `origin/${ref}`], dir).split('\n').filter(Boolean)

// main <- base (PR A: a.txt) <- child (PR B: b.txt, built on A's first head)
function stack() {
  const originDir = path.join(root, 'origin.git')
  const repo = path.join(root, 'repo')
  sh('git', ['init', '--quiet', '--bare', originDir])
  sh('git', ['clone', '--quiet', originDir, repo])
  sh('git', ['config', 'user.email', 't@t'], repo)
  sh('git', ['config', 'user.name', 'T'], repo)
  commit(repo, 'README.md', 'hello\n', 'init')
  sh('git', ['branch', '-M', 'main'], repo)
  sh('git', ['push', '-q', '-u', 'origin', 'main'], repo)
  sh('git', ['checkout', '-q', '-b', 'base'], repo)
  commit(repo, 'a.txt', 'a1\n', 'A: first')
  sh('git', ['push', '-q', '-u', 'origin', 'base'], repo)
  const oldBase = remoteSha(repo, 'base')
  sh('git', ['checkout', '-q', '-b', 'child'], repo)
  commit(repo, 'b.txt', 'b\n', 'B: work')
  sh('git', ['push', '-q', '-u', 'origin', 'child'], repo)
  sh('git', ['checkout', '-q', 'base'], repo)
  return { repo, oldBase }
}

describe('rebaseAndRetest restacking a PR onto its base PR (marvin#1680)', () => {
  it('a new commit on the base: the child is rebased onto it, tested, and pushed', async () => {
    const { repo } = stack()
    commit(repo, 'a2.txt', 'more\n', 'A: second')
    sh('git', ['push', '-q', 'origin', 'base'], repo)
    const runTests = vi.fn().mockResolvedValue(undefined)
    const before = remoteSha(repo, 'child')
    const r = await rebaseAndRetest('child', realExec, repo, runTests, 'base', null, null, undefined, roomy)
    // main (#1094) also returns the pushed commit (sha) and the head before it (preSha) for the post-gate CI wait
    expect(r).toEqual({ ok: true, sha: remoteSha(repo, 'child'), preSha: before })
    expect(r.sha).not.toBe(before)
    expect(runTests).toHaveBeenCalledTimes(1)
    expect(filesOn(repo, 'child')).toEqual(['README.md', 'a.txt', 'a2.txt', 'b.txt'])
  })

  it('a base force-pushed with its history rewritten: `onto` drops the old base commits instead of replaying them', async () => {
    const { repo, oldBase } = stack()
    // The base's only commit is rewritten: same file, different content. Replaying the old one would conflict.
    sh('git', ['reset', '-q', '--hard', 'main'], repo)
    commit(repo, 'a.txt', 'a-rewritten\n', 'A: rewritten')
    sh('git', ['push', '-q', '--force', 'origin', 'base'], repo)
    const before = remoteSha(repo, 'child')
    const r = await rebaseAndRetest('child', realExec, repo, async () => {}, 'base', null, null, undefined, roomy, null, null, { onto: oldBase })
    expect(r).toEqual({ ok: true, sha: remoteSha(repo, 'child'), preSha: before })
    expect(logOn(repo, 'child')).toEqual(['B: work', 'A: rewritten', 'init'])
  })

  it('without `onto`, the same rewrite is reported as a conflict (so the caller can send it to conflict repair)', async () => {
    const { repo } = stack()
    sh('git', ['reset', '-q', '--hard', 'main'], repo)
    commit(repo, 'a.txt', 'a-rewritten\n', 'A: rewritten')
    sh('git', ['push', '-q', '--force', 'origin', 'base'], repo)
    const before = remoteSha(repo, 'child')
    const r = await rebaseAndRetest('child', realExec, repo, async () => {}, 'base', null, null, undefined, roomy)
    expect(r.ok).toBe(false)
    expect(r.conflict).toBe(true)
    expect(remoteSha(repo, 'child')).toBe(before)
  })

  it('the base moved while the tests ran: nothing is pushed, and the result says stale', async () => {
    const { repo } = stack()
    commit(repo, 'a2.txt', 'more\n', 'A: second')
    sh('git', ['push', '-q', 'origin', 'base'], repo)
    const before = remoteSha(repo, 'child')
    const stillCurrent = vi.fn(async () => false)
    const r = await rebaseAndRetest('child', realExec, repo, async () => {}, 'base', null, null, undefined, roomy, null, null, { stillCurrent })
    expect(r).toMatchObject({ ok: false, stale: true })
    expect(stillCurrent).toHaveBeenCalledTimes(1)
    expect(stillCurrent.mock.calls[0][0]).toContain(scratch) // asked about the scratch clone it rebased in
    expect(remoteSha(repo, 'child')).toBe(before)
    expect(readdirSync(scratch).filter((n) => n.startsWith('mr-merge-gate-'))).toEqual([])
  })

  it('a stillCurrent check that throws counts as stale: never push what cannot be shown current', async () => {
    const { repo } = stack()
    commit(repo, 'a2.txt', 'more\n', 'A: second')
    sh('git', ['push', '-q', 'origin', 'base'], repo)
    const before = remoteSha(repo, 'child')
    const r = await rebaseAndRetest('child', realExec, repo, async () => {}, 'base', null, null, undefined, roomy, null, null, { stillCurrent: async () => { throw new Error('offline') } })
    expect(r).toMatchObject({ ok: false, stale: true })
    expect(remoteSha(repo, 'child')).toBe(before)
  })

  it('low disk: refused before any clone, marked as the disk, branch untouched', async () => {
    const { repo } = stack()
    commit(repo, 'a2.txt', 'more\n', 'A: second')
    sh('git', ['push', '-q', 'origin', 'base'], repo)
    const before = remoteSha(repo, 'child')
    const r = await rebaseAndRetest('child', realExec, repo, async () => {}, 'base', null, null, undefined, tight)
    expect(r).toMatchObject({ ok: false, disk: true })
    expect(remoteSha(repo, 'child')).toBe(before)
  })

  it('failing tests: not pushed, and neither stale, conflict nor disk', async () => {
    const { repo } = stack()
    commit(repo, 'a2.txt', 'more\n', 'A: second')
    sh('git', ['push', '-q', 'origin', 'base'], repo)
    const r = await rebaseAndRetest('child', realExec, repo, async () => { throw new Error('1 failed') }, 'base', null, null, undefined, roomy)
    expect(r.ok).toBe(false)
    expect(r.stale || r.conflict || r.disk).toBeFalsy()
  })
})

describe('restackBranch / restackRepair / restackWhere: the restack wired to the gate (marvin#1680)', () => {
  it('rebases the stacked branch onto the base PR\'s branch (not main), passing onto and stillCurrent through', async () => {
    const rebase = vi.fn(async () => ({ ok: true }))
    const stillCurrent = async () => true
    const r = await restackBranch({ repo: 'G-Eskayo/marvin', head: 'b', parent: 'a', onto: 'abc', stillCurrent }, { rebase, exec: vi.fn() })
    expect(r).toEqual({ ok: true })
    const args = rebase.mock.calls[0]
    expect(args[0]).toBe('b')
    expect(args[4]).toBe('a')
    expect(args[11]).toEqual({ onto: 'abc', stillCurrent })
  })

  it('another project uses its own clone, tests and resolver from its profile', async () => {
    const rebase = vi.fn(async () => ({ ok: true }))
    const runTests = vi.fn()
    const gateContext = vi.fn(async () => ({ clone: '/other', base: 'develop', runTests, resolveConflicts: null }))
    await restackBranch({ repo: 'G-Eskayo/other', head: 'b', parent: 'a' }, { rebase, gateContext, exec: vi.fn() })
    expect(rebase.mock.calls[0][2]).toBe('/other')
    expect(rebase.mock.calls[0][3]).toBe(runTests)
    expect(rebase.mock.calls[0][4]).toBe('a')
  })

  it('a hung restack is cut off at its limit and its commands aborted', async () => {
    let signal
    const exec = vi.fn((cmd, args, opts) => { signal = opts?.signal; return new Promise(() => {}) })
    const rebase = (head, run) => run('git', ['fetch'])
    const r = await restackBranch({ repo: 'G-Eskayo/marvin', head: 'b', parent: 'a' }, { rebase, exec, timeoutMs: 20 })
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/cut off/)
    expect(signal?.aborted).toBe(true)
  })

  it('restackWhere: marvin is the engine clone on main; a project the gate cannot use throws', async () => {
    expect((await restackWhere('G-Eskayo/marvin')).base).toBe('main')
    await expect(restackWhere('G-Eskayo/nope', vi.fn(), async () => { throw new Error('not set up') })).rejects.toThrow(/not set up/)
  })

  it('restackRepair runs conflict_repair.py restack and reads its JSON, on success and on a declined repair', async () => {
    const ok = vi.fn(async () => ({ stdout: 'noise\n{"outcome": "repaired", "detail": "d"}\n' }))
    expect(await restackRepair({ repo: 'o/r', head: 'b', base: 'a' }, ok)).toEqual({ outcome: 'repaired', detail: 'd' })
    expect(ok.mock.calls[0][1].slice(1)).toEqual(['restack', 'o/r', 'b', 'a'])
    const declined = vi.fn(async () => { const e = new Error('exit 1'); e.stdout = '{"outcome": "rebuild", "reason": "real conflict"}'; throw e })
    expect(await restackRepair({ repo: 'o/r', head: 'b', base: 'a' }, declined)).toMatchObject({ outcome: 'rebuild', reason: 'real conflict' })
    const broken = vi.fn(async () => { throw new Error('python missing') })
    expect(await restackRepair({ repo: 'o/r', head: 'b', base: 'a' }, broken)).toMatchObject({ outcome: 'error' })
  })
})
