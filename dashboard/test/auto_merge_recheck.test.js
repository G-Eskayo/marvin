import { describe, it, expect, vi } from 'vitest'
import { recheckAuto, runQueued } from '../webhook-server/auto_merge_recheck.js'

// marvin#343: right before the merge server merges a PR the auto-merge executor queued, it asks
// lib/auto_merge_executor.py recheck <url>. Anything but a clear yes drops it; the owner's own Approves are never asked.
const URL = 'https://github.com/G-Eskayo/marvin/pull/7'

describe('recheckAuto', () => {
  it('exit 0 is a yes', async () => {
    const exec = vi.fn((cmd, args, opts, cb) => cb(null, 'eligible\n', ''))
    expect(await recheckAuto(URL, { exec, python: 'py', script: 's.py' })).toEqual({ ok: true, why: 'eligible' })
    expect(exec.mock.calls[0][0]).toBe('py')
    expect(exec.mock.calls[0][1]).toEqual(['s.py', 'recheck', URL])
  })

  it('a non-zero exit is a no, with the reason it printed', async () => {
    const exec = (cmd, args, opts, cb) => cb(Object.assign(new Error('exit 1'), { code: 1 }), 'main is red\n', '')
    expect(await recheckAuto(URL, { exec, python: 'py', script: 's.py' })).toEqual({ ok: false, why: 'main is red' })
  })

  it('a crash or a timeout is a no (fails closed)', async () => {
    const exec = (cmd, args, opts, cb) => cb(Object.assign(new Error('killed'), { killed: true }), '', '')
    const r = await recheckAuto(URL, { exec, python: 'py', script: 's.py' })
    expect(r.ok).toBe(false)
    expect(r.why).toMatch(/killed|could not/)
    const throws = () => { throw new Error('spawn ENOENT') }
    expect((await recheckAuto(URL, { exec: throws, python: 'py', script: 's.py' })).ok).toBe(false)
  })
})

describe('runQueued', () => {
  const merge = vi.fn(async () => ({ status: 200, body: { merged: true } }))

  it("the owner's Approve merges without a re-check, recorded as theirs", async () => {
    const recheck = vi.fn()
    merge.mockClear()
    const out = await runQueued(URL, { by: 'you' }, { recheck, merge })
    expect(recheck).not.toHaveBeenCalled()
    expect(merge).toHaveBeenCalledWith(URL, 'you')
    expect(out).toEqual({ status: 200, body: { merged: true } })
  })

  it('an auto item that passes the re-check merges, recorded as auto', async () => {
    merge.mockClear()
    await runQueued(URL, { by: 'auto' }, { recheck: async () => ({ ok: true, why: 'eligible' }), merge })
    expect(merge).toHaveBeenCalledWith(URL, 'auto')
  })

  it('an auto item the re-check refuses is not merged: AUTO_RECHECK, with why', async () => {
    merge.mockClear()
    const out = await runQueued(URL, { by: 'auto' }, { recheck: async () => ({ ok: false, why: 'touches a core file' }), merge })
    expect(merge).not.toHaveBeenCalled()
    expect(out).toEqual({ status: 409, body: { code: 'AUTO_RECHECK', message: 'touches a core file' } })
  })

  it('memory-queue and unknown or missing items keep their old meaning: merged as the owner', async () => {
    merge.mockClear()
    await runQueued(URL, { by: 'memory-queue' }, { recheck: vi.fn(), merge })
    await runQueued(URL, null, { recheck: vi.fn(), merge })
    expect(merge.mock.calls.map((c) => c[1])).toEqual(['you', 'you'])
  })
})
