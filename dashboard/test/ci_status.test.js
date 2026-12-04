import { describe, it, expect, vi } from 'vitest'
import { ciState, assertChecksGreen } from '../webhook-server/ci_status.js'
import { MergeFailure } from '../webhook-server/failure.js'

const run = (name, status, conclusion) => ({ __typename: 'CheckRun', name, status, conclusion })
const ctx = (name, state) => ({ __typename: 'StatusContext', context: name, state })

describe('ciState: what GitHub says about a PR\'s checks', () => {
  it('no checks at all (a repo without CI) is "none", never a block', () => {
    expect(ciState(null)).toEqual({ state: 'none', failing: [], pending: [] })
    expect(ciState([])).toEqual({ state: 'none', failing: [], pending: [] })
  })
  it('all completed and successful (skipped and neutral count as fine) is passing', () => {
    expect(ciState([run('a', 'COMPLETED', 'SUCCESS'), run('b', 'COMPLETED', 'SKIPPED'), run('c', 'COMPLETED', 'NEUTRAL'), ctx('d', 'SUCCESS')]).state).toBe('passing')
  })
  it('any failure-like conclusion fails it, and names which checks', () => {
    for (const c of ['FAILURE', 'TIMED_OUT', 'CANCELLED', 'ACTION_REQUIRED', 'STARTUP_FAILURE']) {
      expect(ciState([run('swift', 'COMPLETED', c), run('ok', 'COMPLETED', 'SUCCESS')])).toMatchObject({ state: 'failing', failing: ['swift'] })
    }
    expect(ciState([ctx('legacy', 'FAILURE')])).toMatchObject({ state: 'failing', failing: ['legacy'] })
    expect(ciState([ctx('legacy', 'ERROR')]).state).toBe('failing')
  })
  it('anything still queued or running is pending, and names it', () => {
    expect(ciState([run('build', 'IN_PROGRESS', null), run('ok', 'COMPLETED', 'SUCCESS')])).toMatchObject({ state: 'pending', pending: ['build'] })
    expect(ciState([run('q', 'QUEUED', null)]).state).toBe('pending')
    expect(ciState([ctx('legacy', 'PENDING')]).state).toBe('pending')
  })
  it('a failure outranks pending: no point waiting for the rest', () => {
    expect(ciState([run('a', 'COMPLETED', 'FAILURE'), run('b', 'IN_PROGRESS', null)]).state).toBe('failing')
  })
})

describe('assertChecksGreen', () => {
  const PR = 'https://github.com/G-Eskayo/clarity-captions/pull/57'
  const viewing = (rollup) => vi.fn().mockResolvedValue({ stdout: JSON.stringify({ statusCheckRollup: rollup }) })

  it('passes for passing checks and for a repo with none', async () => {
    await expect(assertChecksGreen(PR, viewing([run('a', 'COMPLETED', 'SUCCESS')]))).resolves.toBeUndefined()
    await expect(assertChecksGreen(PR, viewing([]))).resolves.toBeUndefined()
  })
  it('failing checks send the PR back: it is the code that is wrong', async () => {
    await expect(assertChecksGreen(PR, viewing([run('CaptionCore unit tests', 'COMPLETED', 'FAILURE')]))).rejects.toMatchObject({
      payload: { code: 'CI_FAILED', action: 'reengage', message: expect.stringContaining('CaptionCore unit tests') }
    })
  })
  it('running checks refuse without sending it back: just wait', async () => {
    await expect(assertChecksGreen(PR, viewing([run('build', 'IN_PROGRESS', null)]))).rejects.toMatchObject({
      payload: { code: 'CI_PENDING', action: 'escalate', message: expect.stringContaining('build') }
    })
    await expect(assertChecksGreen(PR, viewing([run('build', 'IN_PROGRESS', null)]))).rejects.toBeInstanceOf(MergeFailure)
  })
  it('does not block on a metadata hiccup', async () => {
    await expect(assertChecksGreen(PR, vi.fn().mockRejectedValue(new Error('boom')))).resolves.toBeUndefined()
    await expect(assertChecksGreen(PR, vi.fn().mockResolvedValue({ stdout: 'not json' }))).resolves.toBeUndefined()
  })
})

// marvin#1099: the merge gate is the check. GitHub's copy of a check the gate runs itself doesn't block; a check the
// gate doesn't run (the secret scan) still does.
describe('ciState with checks the gate covers', () => {
  const GATE = ['Rules', 'Python tests', 'Dashboard unit tests']
  it('a cancelled, failed or pending Python job no longer blocks when the gate runs Python itself', () => {
    for (const c of [run('Python tests', 'COMPLETED', 'CANCELLED'), run('Python tests', 'COMPLETED', 'FAILURE'), run('Python tests', 'QUEUED', null)]) {
      expect(ciState([c, run('Secret and transcript scan', 'COMPLETED', 'SUCCESS')], { ignore: GATE }).state).toBe('passing')
    }
  })
  it('a check the gate does not run still blocks', () => {
    expect(ciState([run('Secret and transcript scan', 'COMPLETED', 'FAILURE'), run('Python tests', 'COMPLETED', 'SUCCESS')], { ignore: GATE }))
      .toMatchObject({ state: 'failing', failing: ['Secret and transcript scan'] })
    expect(ciState([run('Secret and transcript scan', 'IN_PROGRESS', null)], { ignore: GATE }).state).toBe('pending')
  })
  it('commit statuses are matched by their context name too', () => {
    expect(ciState([ctx('Python tests', 'FAILURE')], { ignore: GATE }).state).toBe('none')
    expect(ciState([ctx('other', 'FAILURE')], { ignore: GATE }).state).toBe('failing')
  })
  it('only ignored checks present reads as none (nothing GitHub-only to wait for)', () => {
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')], { ignore: GATE })).toEqual({ state: 'none', failing: [], pending: [] })
  })
  it('with no ignore list the behaviour is exactly as before', () => {
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')]).state).toBe('failing')
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')], {}).state).toBe('failing')
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')], { ignore: null }).state).toBe('failing')
  })
  it('names must match exactly: a similar name is not covered', () => {
    expect(ciState([run('Python tests (slow)', 'COMPLETED', 'FAILURE')], { ignore: GATE }).state).toBe('failing')
  })
})

describe('assertChecksGreen with checks the gate covers', () => {
  const answer = (rollup) => vi.fn(async () => ({ stdout: JSON.stringify({ statusCheckRollup: rollup }) }))
  it('does not refuse a PR whose only red check is one the gate runs', async () => {
    await expect(assertChecksGreen('https://github.com/o/r/pull/1', answer([run('Python tests', 'COMPLETED', 'CANCELLED')]), { ignore: ['Python tests'] })).resolves.toBeUndefined()
  })
  it('still sends back a PR whose GitHub-only check failed', async () => {
    await expect(assertChecksGreen('https://github.com/o/r/pull/1', answer([run('Secret and transcript scan', 'COMPLETED', 'FAILURE')]), { ignore: ['Python tests'] }))
      .rejects.toMatchObject({ payload: { code: 'CI_FAILED' } })
  })
})

describe('gateCheckNames and postGateStatus (marvin#1099)', () => {
  it('names the checks the gate runs and leaves out the CI-only ones', async () => {
    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const { gateCheckNames } = await import('../webhook-server/ci_status.js')
    const d = mkdtempSync(join(tmpdir(), 'gate-'))
    mkdirSync(join(d, '.github'))
    writeFileSync(join(d, '.github', 'required-checks.json'), JSON.stringify({ checks: [{ id: 'python', name: 'Python tests' }, { id: 'rules', name: 'Rules', where: 'both' },
      { id: 'secret-scan', name: 'Secret and transcript scan', where: 'ci' }] }))
    expect(gateCheckNames(d)).toEqual(['Python tests', 'Rules'])
  })
  it('a missing, broken or odd list covers nothing', async () => {
    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const { gateCheckNames } = await import('../webhook-server/ci_status.js')
    const dirWith = (text) => {
      const d = mkdtempSync(join(tmpdir(), 'gate-'))
      mkdirSync(join(d, '.github'))
      if (text !== null) writeFileSync(join(d, '.github', 'required-checks.json'), text)
      return d
    }
    for (const t of [null, '{not json', '{"checks": "x"}', '{"checks": [{"id": 1}]}']) expect(gateCheckNames(dirWith(t))).toEqual([])
  })
  it("this repo's own list covers every required check, the secret scan too (#1101): no merge waits on GitHub", async () => {
    const { resolve } = await import('path')
    const { gateCheckNames } = await import('../webhook-server/ci_status.js')
    const names = gateCheckNames(resolve(import.meta.dirname, '..', '..'))
    expect(names).toEqual(expect.arrayContaining(['Python tests', 'Rules', 'Dashboard unit tests', 'Secret and transcript scan']))
  })
  it('posts a MARVIN gate success on the PR head', async () => {
    const { postGateStatus } = await import('../webhook-server/ci_status.js')
    const calls = []
    const exec = async (cmd, args) => { calls.push(args); return { stdout: args[1] === 'view' ? 'a'.repeat(40) : '' } }
    expect(await postGateStatus('https://github.com/G-Eskayo/marvin/pull/1093', exec, ['Python tests'])).toBe(true)
    expect(calls[1]).toEqual(expect.arrayContaining(['api', `repos/G-Eskayo/marvin/statuses/${'a'.repeat(40)}`, 'state=success', 'context=MARVIN gate']))
  })
  it('a failed post, an odd head or a non-PR url never throws', async () => {
    const { postGateStatus } = await import('../webhook-server/ci_status.js')
    expect(await postGateStatus('https://github.com/o/r/pull/1', async () => { throw new Error('403') })).toBe(false)
    expect(await postGateStatus('https://github.com/o/r/pull/1', async () => ({ stdout: 'not-a-sha' }))).toBe(false)
    expect(await postGateStatus('not a url', async () => ({ stdout: '' }))).toBe(false)
  })
})

describe('requiredCheckNames (marvin#1094): every name branch protection requires, CI-only ones too', () => {
  it('includes CI-only checks that gateCheckNames leaves out; unreadable -> []', async () => {
    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const { requiredCheckNames, gateCheckNames } = await import('../webhook-server/ci_status.js')
    const d = mkdtempSync(join(tmpdir(), 'req-'))
    mkdirSync(join(d, '.github'))
    writeFileSync(join(d, '.github', 'required-checks.json'), JSON.stringify({ checks: [{ name: 'Rules' }, { name: 'Secret scan', where: 'ci' }, { nope: 1 }] }))
    expect(requiredCheckNames(d)).toEqual(['Rules', 'Secret scan'])
    expect(gateCheckNames(d)).toEqual(['Rules'])
    expect(requiredCheckNames(join(d, 'missing'))).toEqual([])
  })
})

describe('newer() export', () => {
  it('returns the more recent run by startedAt', async () => {
    const { newer } = await import('../webhook-server/ci_status.js')
    const a = { startedAt: '2026-10-20T10:00:00Z', done: true }
    const b = { startedAt: '2026-10-20T11:00:00Z', done: true }
    expect(newer(a, b)).toBe(b)
    expect(newer(b, a)).toBe(b)
  })
  it('prefers a pending run over a finished one when neither has a start time', async () => {
    const { newer } = await import('../webhook-server/ci_status.js')
    const done = { startedAt: null, done: true }
    const pending = { startedAt: null, done: false }
    expect(newer(done, pending)).toBe(pending)
  })
})

describe('ciOnlyCheckNames: filters checks where === "ci"', () => {
  it('returns only CI-only checks, not gate checks', async () => {
    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const { ciOnlyCheckNames } = await import('../webhook-server/ci_status.js')
    const d = mkdtempSync(join(tmpdir(), 'ci-only-'))
    mkdirSync(join(d, '.github'))
    writeFileSync(join(d, '.github', 'required-checks.json'), JSON.stringify({ checks: [
      { id: 'python', name: 'Python tests', where: 'both' },
      { id: 'rules', name: 'Rules', where: 'both' },
      { id: 'secret-scan', name: 'Secret and transcript scan', where: 'ci' },
      { id: 'extra', name: 'Extra CI check', where: 'ci' }
    ] }))
    expect(ciOnlyCheckNames(d)).toEqual(['Secret and transcript scan', 'Extra CI check'])
  })
  it('returns empty when unreadable or broken', async () => {
    const { mkdtempSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const { ciOnlyCheckNames } = await import('../webhook-server/ci_status.js')
    const d = mkdtempSync(join(tmpdir(), 'bad-'))
    expect(ciOnlyCheckNames(d)).toEqual([])
    expect(ciOnlyCheckNames(join(d, 'missing'))).toEqual([])
  })
})

describe('requiredCheckState: classify rollup for GitHub-only checks', () => {
  it('returns passing when all required checks passed', async () => {
    const { requiredCheckState } = await import('../webhook-server/ci_status.js')
    const rollup = [
      run('Python tests', 'COMPLETED', 'SUCCESS'),
      run('Secret scan', 'COMPLETED', 'SUCCESS')
    ]
    expect(requiredCheckState(rollup, ['Python tests', 'Secret scan']).state).toBe('passing')
  })
  it('returns failing when a required check failed', async () => {
    const { requiredCheckState } = await import('../webhook-server/ci_status.js')
    const rollup = [
      run('Python tests', 'COMPLETED', 'SUCCESS'),
      run('Secret scan', 'COMPLETED', 'FAILURE')
    ]
    expect(requiredCheckState(rollup, ['Python tests', 'Secret scan'])).toMatchObject({
      state: 'failing',
      failing: ['Secret scan']
    })
  })
  it('classifies CANCELLED and TIMED_OUT as pending, not failing', async () => {
    const { requiredCheckState } = await import('../webhook-server/ci_status.js')
    for (const concl of ['CANCELLED', 'TIMED_OUT']) {
      const rollup = [run('Secret scan', 'COMPLETED', concl)]
      expect(requiredCheckState(rollup, ['Secret scan'])).toMatchObject({
        state: 'pending',
        pending: ['Secret scan']
      })
    }
  })
  it('returns pending when a check is still running', async () => {
    const { requiredCheckState } = await import('../webhook-server/ci_status.js')
    const rollup = [
      run('Python tests', 'COMPLETED', 'SUCCESS'),
      run('Secret scan', 'IN_PROGRESS', null)
    ]
    expect(requiredCheckState(rollup, ['Python tests', 'Secret scan'])).toMatchObject({
      state: 'pending',
      pending: ['Secret scan']
    })
  })
  it('ignores checks not in the names list', async () => {
    const { requiredCheckState } = await import('../webhook-server/ci_status.js')
    const rollup = [
      run('Python tests', 'COMPLETED', 'SUCCESS'),
      run('Optional check', 'COMPLETED', 'FAILURE')
    ]
    expect(requiredCheckState(rollup, ['Python tests']).state).toBe('passing')
  })
})

describe('waitForRequiredChecks: poll for GitHub-only checks', () => {
  it('returns immediately when checks are passing', async () => {
    const { waitForRequiredChecks } = await import('../webhook-server/ci_status.js')
    const passing = [run('Secret scan', 'COMPLETED', 'SUCCESS')]
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        return { stdout: JSON.stringify({ statusCheckRollup: passing }) }
      }
      return { stdout: JSON.stringify({ headRefOid: 'abc1234' }) }
    })
    const result = await waitForRequiredChecks('https://github.com/o/r/pull/1', exec, {
      sha: 'newsha',
      preSha: 'oldsha',
      names: ['Secret scan'],
      timeoutMs: 5000,
      pollMs: 100,
      sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
      now: () => 0
    })
    expect(result).toEqual({ ok: true })
  })

  it('polls while head is sha or preSha, stops if head moves', async () => {
    const { waitForRequiredChecks } = await import('../webhook-server/ci_status.js')
    let calls = 0
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        calls++
        const rollups = [
          [run('Secret scan', 'IN_PROGRESS', null)],
          [run('Secret scan', 'IN_PROGRESS', null)],
          [run('Secret scan', 'COMPLETED', 'SUCCESS')]
        ]
        return { stdout: JSON.stringify({ statusCheckRollup: rollups[Math.min(calls - 1, 2)] }) }
      }
      if (args.includes('rev-parse')) return { stdout: 'newsha\n' }
      return { stdout: JSON.stringify({ headRefOid: 'abc1234' }) }
    })
    const sleep = vi.fn((ms) => new Promise((r) => setTimeout(r, ms)))
    const result = await waitForRequiredChecks('https://github.com/o/r/pull/1', exec, {
      sha: 'newsha',
      preSha: 'oldsha',
      names: ['Secret scan'],
      timeoutMs: 10000,
      pollMs: 10,
      sleep,
      now: () => 0
    })
    expect(result.ok).toBe(true)
    expect(sleep.mock.calls.length).toBeGreaterThan(0)
  })

  it('throws HEAD_MOVED when head changes to something other than sha/preSha', async () => {
    const { waitForRequiredChecks } = await import('../webhook-server/ci_status.js')
    let calls = 0
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        calls++
        const headRefOid = calls <= 2 ? 'newsha' : 'different'
        return { stdout: JSON.stringify({ statusCheckRollup: [run('Secret scan', 'IN_PROGRESS', null)], headRefOid }) }
      }
      return { stdout: '' }
    })
    await expect(waitForRequiredChecks('https://github.com/o/r/pull/1', exec, {
      sha: 'newsha',
      preSha: 'oldsha',
      names: ['Secret scan'],
      timeoutMs: 10000,
      pollMs: 10,
      sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
      now: () => 0
    })).rejects.toMatchObject({ payload: { code: 'HEAD_MOVED' } })
  })

  it('throws CI_TIMEOUT when checks do not finish in time', async () => {
    const { waitForRequiredChecks } = await import('../webhook-server/ci_status.js')
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        return { stdout: JSON.stringify({ statusCheckRollup: [run('Secret scan', 'IN_PROGRESS', null)] }) }
      }
      if (args.includes('rev-parse')) return { stdout: 'newsha\n' }
      return { stdout: '' }
    })
    let now = 0
    await expect(waitForRequiredChecks('https://github.com/o/r/pull/1', exec, {
      sha: 'newsha',
      preSha: 'oldsha',
      names: ['Secret scan'],
      timeoutMs: 100,
      pollMs: 10,
      sleep: (ms) => { now += ms; return Promise.resolve() },
      now: () => now
    })).rejects.toMatchObject({ payload: { code: 'CI_TIMEOUT' } })
  })

  it('throws CI_FAILED when a required check fails', async () => {
    const { waitForRequiredChecks } = await import('../webhook-server/ci_status.js')
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        return { stdout: JSON.stringify({ statusCheckRollup: [run('Secret scan', 'COMPLETED', 'FAILURE')] }) }
      }
      if (args.includes('rev-parse')) return { stdout: 'newsha\n' }
      return { stdout: '' }
    })
    await expect(waitForRequiredChecks('https://github.com/o/r/pull/1', exec, {
      sha: 'newsha',
      preSha: 'oldsha',
      names: ['Secret scan'],
      timeoutMs: 5000,
      pollMs: 100,
      sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
      now: () => 0
    })).rejects.toMatchObject({ payload: { code: 'CI_FAILED' } })
  })
})
