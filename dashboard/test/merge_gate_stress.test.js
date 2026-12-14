import { describe, it, expect, vi } from 'vitest'
import path from 'path'
import { stressCheckTests, stressVerdict, collectTestFiles, VENV_PYTHON } from '../webhook-server/stress_check.js'
import { summarizeGateFailure } from '../webhook-server/failure.js'

const SCRATCH = '/tmp/scratch'
const everything = () => true

// exec fake: git diff answers `diff`; each test run answers from `runs[file]` in order ('pass' | an Error | 'pass').
function fakeExec(diff, runs = {}) {
  const calls = []
  const exec = vi.fn(async (cmd, args, opts) => {
    calls.push({ cmd, args, opts })
    if (cmd === 'git') return { stdout: diff, stderr: '' }
    const file = cmd === 'npm' ? `dashboard/${args.at(-1)}` : args[2]
    const next = (runs[file] || []).shift() ?? 'pass'
    if (next === 'pass') return { stdout: '', stderr: '' }
    throw next
  })
  return { exec, calls }
}
const fail = (extra = {}) => Object.assign(new Error('Command failed'), { code: 1, stdout: '1 failed', stderr: '', ...extra })
const noLoad = () => ({ stop: () => {} })

describe('collectTestFiles', () => {
  it('asks git for changed files without deletions, against the given base', async () => {
    const { exec, calls } = fakeExec('lib/tests/test_a.py\n')
    await collectTestFiles(SCRATCH, { exec, base: 'origin/feature', exists: everything })
    expect(calls[0].args).toEqual(['diff', '--name-only', '--diff-filter=d', 'origin/feature', 'HEAD'])
  })

  it('adds lib/tests/test_<name>.py for a changed module only when that test exists', async () => {
    const { exec } = fakeExec('lib/has_test.py\nlib/no_test.py\nlib/tests/test_x.py\nREADME.md\n')
    const exists = (p) => !p.endsWith('test_no_test.py')
    const got = await collectTestFiles(SCRATCH, { exec, exists })
    expect(got).toEqual(['lib/tests/test_has_test.py', 'lib/tests/test_x.py'])
  })

  it('drops a listed test file that is not in the checkout', async () => {
    const { exec } = fakeExec('lib/tests/test_gone.py\ndashboard/test/a.test.js\n')
    const got = await collectTestFiles(SCRATCH, { exec, exists: (p) => !p.includes('test_gone') })
    expect(got).toEqual(['dashboard/test/a.test.js'])
  })

  it('an unreadable diff gives nothing to stress', async () => {
    const exec = vi.fn().mockRejectedValue(new Error('bad revision'))
    expect(await collectTestFiles(SCRATCH, { exec, exists: everything })).toEqual([])
  })
})

describe('stressCheckTests', () => {
  it('no test files: skipped, and no load generator is started', async () => {
    const load = vi.fn(noLoad)
    const { exec } = fakeExec('README.md\n')
    const r = await stressCheckTests(SCRATCH, { exec, exists: everything, load })
    expect(r).toMatchObject({ ok: true, skipped: true })
    expect(load).not.toHaveBeenCalled()
  })

  it('pytest runs with the venv python and a venv-first PATH; vitest runs from dashboard/ with its own path', async () => {
    const { exec, calls } = fakeExec('lib/tests/test_a.py\ndashboard/test/b.test.jsx\n')
    await stressCheckTests(SCRATCH, { exec, exists: everything, load: noLoad, reps: 1, env: { PATH: '/usr/bin' } })
    const py = calls.find((c) => c.cmd === VENV_PYTHON)
    expect(py.args.slice(0, 3)).toEqual(['-m', 'pytest', 'lib/tests/test_a.py'])
    expect(py.opts.env.PATH.split(path.delimiter)[0]).toBe(path.dirname(VENV_PYTHON))
    expect(py.opts.env.MARVIN_MERGE_GATE).toBe('1')
    const js = calls.find((c) => c.cmd === 'npm')
    expect(js.opts.cwd).toBe(path.join(SCRATCH, 'dashboard'))
    expect(js.args).toEqual(['exec', '--', 'vitest', 'run', 'test/b.test.jsx'])
    expect(calls.some((c) => c.cmd === 'python')).toBe(false)
  })

  it('the load generator is stopped as soon as the reps finish, not left to run its whole budget', async () => {
    const stop = vi.fn()
    const load = vi.fn(() => ({ stop }))
    const { exec } = fakeExec('lib/tests/test_a.py\n')
    await stressCheckTests(SCRATCH, { exec, exists: everything, load, reps: 2, wallClockMs: 120_000 })
    expect(load).toHaveBeenCalledWith(120, SCRATCH)
    expect(stop).toHaveBeenCalledTimes(1)
  })

  it('failing some reps is flaky; failing every rep is a failure, not a flake', async () => {
    const { exec } = fakeExec('lib/tests/test_some.py\nlib/tests/test_all.py\nlib/tests/test_ok.py\n', {
      'lib/tests/test_some.py': ['pass', fail(), 'pass'],
      'lib/tests/test_all.py': [fail(), fail(), fail()]
    })
    const r = await stressCheckTests(SCRATCH, { exec, exists: everything, load: noLoad, reps: 3 })
    expect(r.flaky).toEqual([{ file: 'lib/tests/test_some.py', failed: 1, total: 3 }])
    expect(r.failing).toEqual([{ file: 'lib/tests/test_all.py', failed: 3, total: 3 }])
    expect(r.ok).toBe(false)
    expect(r.ran).toEqual({ 'lib/tests/test_some.py': 3, 'lib/tests/test_all.py': 3, 'lib/tests/test_ok.py': 3 })
  })

  it('an infra error is infra, after one rep, whatever the file', async () => {
    const { exec } = fakeExec('lib/tests/test_a.py\n', { 'lib/tests/test_a.py': [fail({ stderr: 'OSError: [Errno 28] No space left on device' })] })
    const r = await stressCheckTests(SCRATCH, { exec, exists: everything, load: noLoad, reps: 3 })
    expect(r.infra).toEqual([{ file: 'lib/tests/test_a.py', said: 'No space left on device' }])
    expect(r.flaky).toEqual([]) && expect(r.failing).toEqual([])
    expect(r.ran['lib/tests/test_a.py']).toBe(1)
  })

  it('a test that cannot be collected or loaded is malformed, not flaky', async () => {
    const { exec } = fakeExec('lib/tests/test_bad.py\ndashboard/test/bad.test.js\n', {
      'lib/tests/test_bad.py': [fail({ code: 2, stdout: 'ERROR collecting lib/tests/test_bad.py' })],
      'dashboard/test/bad.test.js': [fail({ stderr: 'SyntaxError: Unexpected token' })]
    })
    const r = await stressCheckTests(SCRATCH, { exec, exists: everything, load: noLoad, reps: 3 })
    expect(r.malformed).toEqual([{ file: 'lib/tests/test_bad.py' }, { file: 'dashboard/test/bad.test.js' }])
    expect(r.flaky).toEqual([])
  })

  it('the time cap stops it early and says how far it got', async () => {
    let t = 0
    const { exec } = fakeExec('lib/tests/test_a.py\nlib/tests/test_b.py\n')
    exec.mockImplementation(async (cmd) => { if (cmd === 'git') return { stdout: 'lib/tests/test_a.py\nlib/tests/test_b.py\n' }; t += 60; return { stdout: '' } })
    const r = await stressCheckTests(SCRATCH, { exec, exists: everything, load: noLoad, reps: 3, wallClockMs: 100, now: () => t })
    expect(r.cappedEarly).toBe(true)
    expect(r.ran).toEqual({ 'lib/tests/test_a.py': 2 })
    expect(r.output).toMatch(/stopped at the 0 s cap before every file had 3 runs \(lib\/tests\/test_a.py 2\/3\)/)
  })

  it('samples down to the cap and says so', async () => {
    const files = Array.from({ length: 15 }, (_, i) => `lib/tests/test_${i}.py`).join('\n')
    const { exec } = fakeExec(files)
    const r = await stressCheckTests(SCRATCH, { exec, exists: everything, load: noLoad, cap: 10, reps: 1, random: () => 0.3 })
    expect(r.sampled).toHaveLength(10)
    expect(r.output).toMatch(/sampled 10 of 15 test files/)
  })
})

describe('stressVerdict: what the gate does with a result', () => {
  const base = { ok: true, skipped: false, sampled: ['lib/tests/test_a.py'], cappedEarly: false, ran: { 'lib/tests/test_a.py': 3 }, flaky: [], failing: [], malformed: [], infra: [] }
  const run = (over) => {
    const events = []
    const err = stressVerdict({ ...base, ...over }, { base: 'main', progress: (...a) => events.push(a) })
    return { err, events }
  }

  it('skipped reads as skipped (AC4), never done', () => {
    const { err, events } = run({ skipped: true, sampled: [] })
    expect(err).toBeNull()
    expect(events).toEqual([['stress', 'skipped', { detail: 'no test files changed' }]])
  })

  it('a clean run is done; a capped clean run says it stopped at the cap', () => {
    expect(run({}).events[0].slice(0, 2)).toEqual(['stress', 'done'])
    const capped = run({ cappedEarly: true, ran: { 'lib/tests/test_a.py': 1 } })
    expect(capped.err).toBeNull()
    expect(capped.events[0][2].detail).toMatch(/stopped at the time cap: 1 runs/)
  })

  it("the stress step's own error is shown, and doesn't send the PR back", () => {
    const { err, events } = run({ ok: false, error: 'Stress check error: boom' })
    expect(err).toBeNull()
    expect(events[0]).toEqual(['stress', 'skipped', { detail: 'not run: Stress check error: boom', logDetail: true }])
  })

  it('flaky is GATE_FLAKY, and its files are the failing tests recordFlaky gets', () => {
    const { err } = run({ ok: false, flaky: [{ file: 'lib/tests/test_a.py', failed: 1, total: 3 }] })
    const s = summarizeGateFailure(err.message)
    expect(s.code).toBe('GATE_FLAKY')
    expect(s.failingTests).toEqual(['lib/tests/test_a.py'])
  })

  it('infra is GATE_INFRA, never a code-fault send-back', () => {
    const { err } = run({ ok: false, infra: [{ file: 'lib/tests/test_a.py', said: 'No space left on device' }] })
    expect(summarizeGateFailure(err.message).code).toBe('GATE_INFRA')
  })

  it('failing every rep or malformed is GATE_TESTS_FAILED, reported distinctly', () => {
    const { err } = run({ ok: false, failing: [{ file: 'lib/tests/test_a.py', failed: 3, total: 3 }], malformed: [{ file: 'lib/tests/test_b.py' }] })
    const s = summarizeGateFailure(err.message)
    expect(s.code).toBe('GATE_TESTS_FAILED')
    expect(err.message).toMatch(/malformed: lib\/tests\/test_b.py could not be collected/)
    expect(err.message).toMatch(/fails under load: lib\/tests\/test_a.py failed 3 of 3 runs/)
    expect(s.failingTests).toEqual(['lib/tests/test_b.py', 'lib/tests/test_a.py'])
  })
})
