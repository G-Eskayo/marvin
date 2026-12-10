import { describe, it, expect } from 'vitest'
import path from 'node:path'
import { homedir } from 'node:os'
import { makeStorageService, defaultRepoRoot, lastJsonLine } from '../electron/main/storage_service.js'

// #1611 review: the old tests checked that the module existed and mocked a global the module never used, which is how
// the wrong repo root (dashboard/, not the repo) went unnoticed. These drive the service through an injected runner.
function fakeRun(stdout = '{}', fail = null) {
  const calls = []
  const run = async (cmd, args, opts) => {
    calls.push({ cmd, args, opts })
    if (fail) { const e = new Error('boom'); e.stderr = fail; throw e }
    return { stdout }
  }
  return { run, calls }
}

describe('repo root', () => {
  it('is the MARVIN repo (~/.agents), never the dashboard folder', () => {
    delete process.env.REPO_ROOT
    expect(defaultRepoRoot()).toBe(path.join(homedir(), '.agents'))
  })
  it('honours REPO_ROOT', () => {
    process.env.REPO_ROOT = '/x/repo'
    try { expect(defaultRepoRoot()).toBe('/x/repo') } finally { delete process.env.REPO_ROOT }
  })
})

describe('getStorageStatus', () => {
  it('runs lib.storage_view with the venv python from the repo root', async () => {
    const { run, calls } = fakeRun('{"machine":"m"}')
    const svc = makeStorageService({ run, repoRoot: '/repo', python: '/py' })
    expect(await svc.getStorageStatus()).toEqual({ machine: 'm' })
    expect(calls[0].cmd).toBe('/py')
    expect(calls[0].args).toEqual(['-m', 'lib.storage_view'])
    expect(calls[0].opts.cwd).toBe('/repo')
  })
  it('turns a failure into an error result, never a throw', async () => {
    const { run } = fakeRun('', 'no module named lib.storage_view')
    const out = await makeStorageService({ run, repoRoot: '/repo', python: '/py' }).getStorageStatus()
    expect(out.error).toBeTruthy()
  })
})

describe('restore and pin read only the last line', () => {
  it('pin: progress lines before the JSON never turn a success into an error', async () => {
    const { run, calls } = fakeRun('hashing /x\ncopying 1.00 GB to mac-mini\n{"id":"a","pinned":1}\n')
    const out = await makeStorageService({ run, repoRoot: '/repo', python: '/py' }).pinItem('a', true)
    expect(out).toEqual({ id: 'a', pinned: 1 })
    expect(calls[0].args).toEqual(['lib/cold_store.py', 'drive', 'pin', 'a'])
    expect(calls[0].opts.cwd).toBe('/repo')
  })
  it('unpin uses the unpin command', async () => {
    const { run, calls } = fakeRun('{"id":"a","pinned":0}')
    await makeStorageService({ run, repoRoot: '/repo', python: '/py' }).pinItem('a', false)
    expect(calls[0].args[2]).toBe('unpin')
  })
  it('restore: the path is the last line, not the progress before it', async () => {
    const { run } = fakeRun('hashing what is back in /Users/x/p\n/Users/x/p\n')
    const out = await makeStorageService({ run, repoRoot: '/repo', python: '/py' }).restoreItem('a')
    expect(out).toEqual({ success: true, path: '/Users/x/p' })
  })
  it('a failed pin reports stderr', async () => {
    const { run } = fakeRun('', "the cold drive isn't connected")
    const out = await makeStorageService({ run, repoRoot: '/repo', python: '/py' }).pinItem('a', true)
    expect(out.error).toContain("isn't connected")
  })
  it('status: the snapshot prints indented, multi-line JSON, and that still parses', async () => {
    const { run } = fakeRun(JSON.stringify({ machine: 'm', catalog: { total_count: 0 } }, null, 2) + '\n')
    expect(await makeStorageService({ run, repoRoot: '/repo', python: '/py' }).getStorageStatus()).toEqual({ machine: 'm', catalog: { total_count: 0 } })
  })
  it('lastJsonLine ignores trailing blanks and refuses output with no JSON line', () => {
    expect(lastJsonLine('x\n{"a":1}\n\n')).toEqual({ a: 1 })
    expect(() => lastJsonLine('no json here')).toThrow()
  })
})
