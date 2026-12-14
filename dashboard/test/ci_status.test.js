import { describe, it, expect, vi } from 'vitest'
import { ciState, assertChecksGreen } from '../webhook-server/ci_status.js'
import { MergeFailure } from '../webhook-server/failure.js'

const run = (name, status, conclusion, completedAt) => ({ __typename: 'CheckRun', name, status, conclusion, completedAt })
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

describe('gateCheckNames and postGateStatus (marvin#1099)', async () => {
  const fs = await import('fs')
  const os = await import('os')
  const path = await import('path')
  const { gateCheckNames, postGateStatus } = await import('../webhook-server/ci_status.js')
  const dirWith = (text) => {
    const d = fs.mkdtempSync(path.join(os.tmpdir(), 'gate-'))
    fs.mkdirSync(path.join(d, '.github'))
    if (text !== null) fs.writeFileSync(path.join(d, '.github', 'required-checks.json'), text)
    return d
  }
  it('names the checks the gate runs and leaves out the CI-only ones', () => {
    const d = dirWith(JSON.stringify({ checks: [{ id: 'python', name: 'Python tests' }, { id: 'rules', name: 'Rules', where: 'both' },
      { id: 'secret-scan', name: 'Secret and transcript scan', where: 'ci' }] }))
    expect(gateCheckNames(d)).toEqual(['Python tests', 'Rules'])
  })
  it('a missing, broken or odd list covers nothing', () => {
    for (const t of [null, '{not json', '{"checks": "x"}', '{"checks": [{"id": 1}]}']) expect(gateCheckNames(dirWith(t))).toEqual([])
  })
  it("this repo's own list covers every required check, the secret scan too (#1101): no merge waits on GitHub", () => {
    const names = gateCheckNames(path.resolve(import.meta.dirname, '..', '..'))
    expect(names).toEqual(expect.arrayContaining(['Python tests', 'Rules', 'Dashboard unit tests', 'Secret and transcript scan']))
  })
  it('posts a MARVIN gate success on the PR head', async () => {
    const calls = []
    const exec = async (cmd, args) => { calls.push(args); return { stdout: args[1] === 'view' ? 'a'.repeat(40) : '' } }
    expect(await postGateStatus('https://github.com/G-Eskayo/marvin/pull/1093', exec, ['Python tests'])).toBe(true)
    expect(calls[1]).toEqual(expect.arrayContaining(['api', `repos/G-Eskayo/marvin/statuses/${'a'.repeat(40)}`, 'state=success', 'context=MARVIN gate']))
  })
  it('a failed post, an odd head or a non-PR url never throws', async () => {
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

// Tests for the "finished" predicate: a check is finished if status=COMPLETED OR (conclusion AND completedAt)
describe('ciState: finished predicate edge cases (marvin#1200)', () => {
  it('test 1: status=COMPLETED with conclusion and completedAt -> finished, not pending', () => {
    expect(ciState([run('build', 'COMPLETED', 'SUCCESS', '2026-12-02T12:00:00Z')]).state).toBe('passing')
  })
  it('test 2: status=COMPLETED with conclusion but missing completedAt -> still finished by status', () => {
    expect(ciState([run('build', 'COMPLETED', 'SUCCESS')]).pending).not.toContain('build')
  })
  it('test 3: status not COMPLETED but has both conclusion and completedAt -> finished, not pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'SUCCESS', '2026-12-02T12:00:00Z')]).pending).not.toContain('build')
  })
  it('test 4: status not COMPLETED, has conclusion but no completedAt -> pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'SUCCESS')]).state).toBe('pending')
  })
  it('test 5: status not COMPLETED, no conclusion but has completedAt -> pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', null, '2026-12-02T12:00:00Z')]).state).toBe('pending')
  })
  it('test 6: status=IN_PROGRESS with conclusion but completedAt is empty string (falsy) -> pending, not finished', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'SUCCESS', '')]).state).toBe('pending')
  })
  it('test 7: status=IN_PROGRESS with unrecognized conclusion but has completedAt -> finished, not pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'UNKNOWN_VERDICT', '2026-12-02T12:00:00Z')]).pending).not.toContain('build')
  })
})

describe('waitForRequiredChecks (marvin#1094): post-gate CI wait on GitHub', async () => {
  const { waitForRequiredChecks } = await import('../webhook-server/ci_status.js')
  const PR = 'https://github.com/G-Eskayo/marvin/pull/1094'
  const SHA = 'a'.repeat(40)
  const PRE_SHA = 'b'.repeat(40)

  it('returns immediately when names is empty', async () => {
    const exec = vi.fn().mockRejectedValue(new Error('should not be called'))
    await expect(waitForRequiredChecks(PR, exec, [], { sha: SHA, preSha: PRE_SHA })).resolves.toBeUndefined()
    expect(exec).not.toHaveBeenCalled()
  })

  it('throws for invalid sha', async () => {
    const exec = vi.fn()
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: 'invalid', preSha: PRE_SHA })).rejects.toThrow('invalid sha')
  })

  it('waits and returns when checks pass', async () => {
    const passing = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ statusCheckRollup: [run('check', 'COMPLETED', 'SUCCESS')], headRefOid: SHA }) })
    await expect(waitForRequiredChecks(PR, passing, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 100, pollMs: 10, now: () => 0 })).resolves.toBeUndefined()
    expect(passing).toHaveBeenCalled()
  })

  it('throws CI_FAILED when checks fail', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ statusCheckRollup: [run('check', 'COMPLETED', 'FAILURE')], headRefOid: SHA }) })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA }))
      .rejects.toMatchObject({ payload: { code: 'CI_FAILED', action: 'reengage' } })
  })

  it('throws CI_TIMEOUT after the deadline', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ statusCheckRollup: [run('check', 'IN_PROGRESS', null)], headRefOid: SHA }) })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 51 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 100, pollMs: 50, sleep, now }))
      .rejects.toMatchObject({ payload: { code: 'CI_TIMEOUT', action: 'escalate' } })
  })

  it('waits through pending checks until they pass', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      const rollup = call === 0 ? [run('check', 'IN_PROGRESS', null)] : [run('check', 'COMPLETED', 'SUCCESS')]
      call++
      return { stdout: JSON.stringify({ statusCheckRollup: rollup, headRefOid: SHA }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now }))
      .resolves.toBeUndefined()
    expect(sleep).toHaveBeenCalled()
  })

  it('handles GitHub metadata errors gracefully (keeps waiting)', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      if (call === 0) { call++; throw new Error('temporary error') }
      return { stdout: JSON.stringify({ statusCheckRollup: [run('check', 'COMPLETED', 'SUCCESS')], headRefOid: SHA }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now }))
      .resolves.toBeUndefined()
  })

  it('returns multiple failing check names', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ statusCheckRollup: [run('check1', 'COMPLETED', 'FAILURE'), run('check2', 'COMPLETED', 'FAILURE')], headRefOid: SHA }) })
    const err = await waitForRequiredChecks(PR, exec, ['check1', 'check2'], { sha: SHA, preSha: PRE_SHA }).catch(e => e)
    expect(err.payload.message).toContain('check1')
    expect(err.payload.message).toContain('check2')
  })

  it('throws HEAD_MOVED if PR head is force-pushed by someone else (after sha is confirmed)', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      // First: old head (GitHub hasn't registered our push yet)
      // Second: our sha (GitHub registered our push)
      // Third: different sha (someone force-pushed it)
      const headRefOid = call === 0 ? PRE_SHA : call === 1 ? SHA : 'd'.repeat(40)
      call++
      return { stdout: JSON.stringify({ statusCheckRollup: [run('check', 'IN_PROGRESS', null)], headRefOid }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now }))
      .rejects.toMatchObject({ payload: { code: 'HEAD_MOVED', action: 'escalate' } })
  })

  it('a head that is neither our sha nor preSha is HEAD_MOVED at once, even before GitHub ever showed our sha (#1580)', async () => {
    const exec = vi.fn(async () => ({ stdout: JSON.stringify({ statusCheckRollup: [], headRefOid: 'c'.repeat(40) }) }))
    let time = 0
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now: () => time }))
      .rejects.toMatchObject({ payload: { code: 'HEAD_MOVED' } })
    expect(exec).toHaveBeenCalledTimes(1)
  })

  it('the old head (preSha) still showing means GitHub has not registered the push yet: keep waiting', async () => {
    let call = 0
    const exec = vi.fn(async () => ({ stdout: JSON.stringify({ statusCheckRollup: [run('check', 'COMPLETED', 'SUCCESS')], headRefOid: call++ === 0 ? PRE_SHA : SHA }) }))
    let time = 0
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now: () => time }))
      .resolves.toBeUndefined()
  })

  it.each([undefined, null, ''])('required checks but no pushed sha (%s) refuses instead of merging unverified (#1580)', async (sha) => {
    const exec = vi.fn().mockRejectedValue(new Error('should not be called'))
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha, preSha: PRE_SHA }))
      .rejects.toMatchObject({ payload: { code: 'CI_UNVERIFIED', action: 'escalate' } })
    expect(exec).not.toHaveBeenCalled()
  })

  it('waits without force-push detection if preSha is not provided', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      const rollup = call === 0 ? [run('check', 'IN_PROGRESS', null)] : [run('check', 'COMPLETED', 'SUCCESS')]
      call++
      return { stdout: JSON.stringify({ statusCheckRollup: rollup, headRefOid: SHA }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, timeoutMs: 1000, pollMs: 10, sleep, now }))
      .resolves.toBeUndefined()
  })

  it('respects custom sleep function', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      const rollup = call === 0 ? [run('check', 'IN_PROGRESS', null)] : [run('check', 'COMPLETED', 'SUCCESS')]
      call++
      return { stdout: JSON.stringify({ statusCheckRollup: rollup, headRefOid: SHA }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async (ms) => { time += ms })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 15, sleep, now }))
      .resolves.toBeUndefined()
    expect(sleep).toHaveBeenCalledWith(15)
  })

  it('waits for GitHub to register the pushed commit (headRefOid race)', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      // First poll: GitHub hasn't registered the push yet
      // Second poll: GitHub has registered it
      const headRefOid = call === 0 ? PRE_SHA : SHA   // the old head until GitHub registers the push
      call++
      return { stdout: JSON.stringify({ statusCheckRollup: [run('check', 'COMPLETED', 'SUCCESS')], headRefOid }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now }))
      .resolves.toBeUndefined()
    // Should have slept at least once while waiting for headRefOid to match
    expect(sleep).toHaveBeenCalled()
  })

  it('filters checks to only required names (defect 1)', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({
      statusCheckRollup: [
        run('required1', 'COMPLETED', 'SUCCESS'),
        run('required2', 'COMPLETED', 'SUCCESS'),
        run('optional-check', 'COMPLETED', 'SUCCESS')  // not in names
      ],
      headRefOid: SHA
    }) })
    // Should pass even with optional check present
    await expect(waitForRequiredChecks(PR, exec, ['required1', 'required2'], { sha: SHA, preSha: PRE_SHA }))
      .resolves.toBeUndefined()
  })

  it('fails if any required check is missing (defect 1)', async () => {
    let call = 0
    const exec = vi.fn(async () => {
      // First poll: missing 'required2'
      // Second poll: has both required checks
      const rollup = call === 0
        ? [run('required1', 'COMPLETED', 'SUCCESS')]
        : [run('required1', 'COMPLETED', 'SUCCESS'), run('required2', 'COMPLETED', 'SUCCESS')]
      call++
      return { stdout: JSON.stringify({ statusCheckRollup: rollup, headRefOid: SHA }) }
    })
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['required1', 'required2'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 1000, pollMs: 10, sleep, now }))
      .resolves.toBeUndefined()
    expect(sleep).toHaveBeenCalled()
  })

  it('uses per-name dedup to pick newest run (defect 3)', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({
      statusCheckRollup: [
        // Old failed run (started earlier)
        { __typename: 'CheckRun', name: 'check', status: 'COMPLETED', conclusion: 'FAILURE', startedAt: '2024-01-01T00:00:00Z' },
        // New rerun still in progress (no startedAt means pending, which is "newer" per the newer() logic)
        { __typename: 'CheckRun', name: 'check', status: 'IN_PROGRESS', conclusion: null, startedAt: null }
      ],
      headRefOid: SHA
    }) })
    // Should wait for the pending rerun, not fail on the old failure
    let time = 0
    const now = vi.fn(() => time)
    const sleep = vi.fn(async () => { time += 10 })
    await expect(waitForRequiredChecks(PR, exec, ['check'], { sha: SHA, preSha: PRE_SHA, timeoutMs: 100, pollMs: 10, sleep, now }))
      .rejects.toMatchObject({ payload: { code: 'CI_TIMEOUT' } })
  })
})
