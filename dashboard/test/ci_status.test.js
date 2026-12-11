import { describe, it, expect, vi } from 'vitest'
import { ciState, assertChecksGreen } from '../webhook-server/ci_status.js'
import { MergeFailure } from '../webhook-server/failure.js'

const run = (name, status, conclusion, startedAt = null, completedAt = null) => ({ __typename: 'CheckRun', name, status, conclusion, startedAt, completedAt })
const ctx = (name, state) => ({ __typename: 'StatusContext', context: name, state })

describe('ciState: what GitHub says about a PR\'s checks', () => {
  it('no checks at all (a repo without CI) is "none", never a block', () => {
    expect(ciState(null)).toEqual({ state: 'none', failing: [], pending: [] })
    expect(ciState([])).toEqual({ state: 'none', failing: [], pending: [] })
  })
  it('all completed and successful (skipped and neutral count as fine) is passing', () => {
    expect(ciState([run('a', 'COMPLETED', 'SUCCESS'), run('b', 'COMPLETED', 'SKIPPED'), run('c', 'COMPLETED', 'NEUTRAL'), ctx('d', 'SUCCESS')]).state).toBe('passing')
  })
  it('any failure-like conclusion fails it, except CANCELLED before it started', () => {
    for (const c of ['FAILURE', 'TIMED_OUT', 'ACTION_REQUIRED', 'STARTUP_FAILURE']) {
      expect(ciState([run('swift', 'COMPLETED', c), run('ok', 'COMPLETED', 'SUCCESS')])).toMatchObject({ state: 'failing', failing: ['swift'] })
    }
    expect(ciState([ctx('legacy', 'FAILURE')])).toMatchObject({ state: 'failing', failing: ['legacy'] })
    expect(ciState([ctx('legacy', 'ERROR')]).state).toBe('failing')
  })

  describe('CANCELLED checks (marvin#1021): a check no runner started is waiting, never green', () => {
    it('CANCELLED with no start time waits (pending), so a check that never ran cannot let a PR merge', () => {
      expect(ciState([run('build', 'COMPLETED', 'CANCELLED', null, '2026-10-21T05:58:50Z')]))
        .toMatchObject({ state: 'pending', pending: ['build'], failing: [] })
    })
    it('CANCELLED after a runner started it is failing', () => {
      const result = ciState([run('build', 'COMPLETED', 'CANCELLED', '2026-10-21T05:58:02Z', '2026-10-21T05:58:50Z')])
      expect(result).toMatchObject({ state: 'failing', failing: ['build'] })
    })
    it('a not-started CANCELLED beside a success still waits', () => {
      expect(ciState([run('build', 'COMPLETED', 'CANCELLED', null), run('ok', 'COMPLETED', 'SUCCESS')]))
        .toMatchObject({ state: 'pending', pending: ['build'] })
    })
    it('a real failure outranks a not-started CANCELLED', () => {
      expect(ciState([run('build', 'COMPLETED', 'CANCELLED', null), run('tests', 'COMPLETED', 'FAILURE')]))
        .toMatchObject({ state: 'failing', failing: ['tests'] })
    })
    it('a missing start field (a rollup source that leaves it out) fails safe: waits', () => {
      const noField = { __typename: 'CheckRun', name: 'build', status: 'COMPLETED', conclusion: 'CANCELLED' }
      expect(ciState([noField]).state).toBe('pending')
    })
    it('the Go zero-time sentinel counts as not started', () => {
      expect(ciState([run('build', 'COMPLETED', 'CANCELLED', '0001-01-01T00:00:00Z')]).state).toBe('pending')
    })
    it('assertChecksGreen refuses to merge while a required check never ran', async () => {
      const viewCheck = vi.fn().mockResolvedValue({
        stdout: JSON.stringify({ statusCheckRollup: [run('build', 'COMPLETED', 'CANCELLED', null)] })
      })
      await expect(assertChecksGreen('https://github.com/o/r/pull/1', viewCheck)).rejects.toBeInstanceOf(MergeFailure)
    })
  })
  const GATE = ['Rules', 'Python tests', 'Dashboard unit tests']
  it('commit statuses are matched by their context name too', () => {
    expect(ciState([ctx('Python tests', 'FAILURE')], { ignore: GATE }).state).toBe('none')
    expect(ciState([ctx('other', 'FAILURE')], { ignore: GATE }).state).toBe('failing')
  })
  it('only ignored checks present reads as none (nothing GitHub-only to wait for)', () => {
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')], { ignore: GATE })).toEqual({ state: 'none', failing: [], pending: [] })
  })
  it('with no ignore list, a not-started CANCELLED waits', () => {
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')]).state).toBe('pending')
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')], {}).state).toBe('pending')
    expect(ciState([run('Python tests', 'COMPLETED', 'CANCELLED')], { ignore: null }).state).toBe('pending')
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
    expect(ciState([run('build', 'COMPLETED', 'SUCCESS', null, '2026-12-02T12:00:00Z')]).state).toBe('passing')
  })
  it('test 2: status=COMPLETED with conclusion but missing completedAt -> still finished by status', () => {
    expect(ciState([run('build', 'COMPLETED', 'SUCCESS')]).pending).not.toContain('build')
  })
  it('test 3: status not COMPLETED but has both conclusion and completedAt -> finished, not pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'SUCCESS', null, '2026-12-02T12:00:00Z')]).pending).not.toContain('build')
  })
  it('test 4: status not COMPLETED, has conclusion but no completedAt -> pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'SUCCESS')]).state).toBe('pending')
  })
  it('test 5: status not COMPLETED, no conclusion but has completedAt -> pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', null, null, '2026-12-02T12:00:00Z')]).state).toBe('pending')
  })
  it('test 6: status=IN_PROGRESS with conclusion but completedAt is empty string (falsy) -> pending, not finished', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'SUCCESS', null, '')]).state).toBe('pending')
  })
  it('test 7: status=IN_PROGRESS with unrecognized conclusion but has completedAt -> finished, not pending', () => {
    expect(ciState([run('build', 'IN_PROGRESS', 'UNKNOWN_VERDICT', null, '2026-12-02T12:00:00Z')]).pending).not.toContain('build')
  })
})
