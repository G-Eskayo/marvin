import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

// marvin#1770: waiting for the machine's one test slot is not the PR's fault. On 2026-12-14 an orphaned test run held
// the Mac mini's slot for 11 hours; every gate's 40-minute limit ran out while it waited, and each was refused as
// "the tests most likely hung", then retried. The limit now counts only time spent working, not time in the slot line,
// and the wait is its own stage. These try to break that: a long wait, a wait that never ends, no wait at all.
vi.mock('../webhook-server/ticket_stages.js', () => ({ recordStage: vi.fn() }))
vi.mock('../webhook-server/failure_log.js', () => ({ recordFailure: vi.fn() }))
vi.mock('../webhook-server/rebase_status.js', () => ({ writeRebaseStatus: vi.fn(), readRebaseStatus: vi.fn(() => ({})) }))
vi.mock('../webhook-server/ui_evidence.js', () => ({ assertUiEvidence: vi.fn(async () => {}) }))
vi.mock('../webhook-server/decisions_gate.js', () => ({ assertDecisions: vi.fn(async () => {}) }))
vi.mock('../webhook-server/changelog.js', () => ({ applyVersionBump: vi.fn().mockResolvedValue(undefined) }))

import { mkdtempSync, rmSync, mkdirSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { mergePr, withGateTimeout, _defaultRunTests } from '../webhook-server/merge.js'
import { MERGE_STAGES, applyMergeEvent, emptyProgress } from '../src/lib/merge_progress.js'

let home, realHome
beforeEach(() => {
  realHome = process.env.HOME
  home = mkdtempSync(path.join(tmpdir(), 'merge-slot-home-'))
  process.env.HOME = home
})
afterEach(() => {
  process.env.HOME = realHome
  rmSync(home, { recursive: true, force: true })
})

const later = (ms, v) => new Promise((res) => setTimeout(() => res(v), ms))
const noop = () => {}

describe('withGateTimeout: time in the slot line does not count', () => {
  it('a gate that waited 80 ms for the slot and then worked 20 ms is not cut off by a 40 ms limit', async () => {
    let waited = 0
    const work = (async () => { await later(80); waited = 80; return later(20, { ok: true }) })()
    // While waiting, the wait so far counts; afterwards, the total.
    const start = Date.now()
    const waitedMs = () => (waited || Math.min(80, Date.now() - start))
    expect(await withGateTimeout(work, 40, () => ({ extendMs: 0 }), noop, noop, waitedMs)).toEqual({ ok: true })
  })

  it('no wait: the limit is the limit, as before', async () => {
    const r = await withGateTimeout(later(200, { ok: true }), 30, () => ({ extendMs: 0, note: 'idle' }), noop, noop, () => 0)
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/did not finish within 1 min and was cut off/)
  })

  it('without a waitedMs it behaves exactly as before (old callers)', async () => {
    const r = await withGateTimeout(new Promise(() => {}), 10, () => ({ extendMs: 0 }))
    expect(r.ok).toBe(false)
  })

  it('a slot that never frees is still bounded: past the longest wait it is cut off, and the message says it was the slot line', async () => {
    const start = Date.now()
    const onCut = vi.fn()
    const r = await withGateTimeout(new Promise(() => {}), 20, () => ({ extendMs: 0 }), noop, onCut, () => Date.now() - start, 60)
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/waiting for the test slot/)
    expect(onCut).toHaveBeenCalledTimes(1)
    expect(Date.now() - start).toBeLessThan(1000)
  })

  it('a waitedMs that throws or returns junk counts as no wait, never a crash', async () => {
    for (const bad of [() => { throw new Error('x') }, () => NaN, () => -5, () => 'soon']) {
      const r = await withGateTimeout(new Promise(() => {}), 10, () => ({ extendMs: 0 }), noop, noop, bad)
      expect(r.ok).toBe(false)
    }
  })
})

describe('the slot wait is its own stage', () => {
  it('MERGE_STAGES has "Waiting for the test slot" between Installing and Tests', () => {
    const keys = MERGE_STAGES.map(([k]) => k)
    expect(keys.indexOf('slot')).toBe(keys.indexOf('installing') + 1)
    expect(keys.indexOf('tests')).toBe(keys.indexOf('slot') + 1)
    expect(MERGE_STAGES.find(([k]) => k === 'slot')[1]).toBe('Waiting for the test slot')
  })

  it('applyMergeEvent accepts the stage (not filed under "queued")', () => {
    const p = applyMergeEvent(emptyProgress(), { id: 'm1', seq: 1, stage: 'slot', state: 'running', at: 1 })
    expect(p.stages.slot?.state).toBe('running')
  })

  it('_defaultRunTests reports slot running before it asks for the slot and done once held, before any test runs', async () => {
    const cwd = mkdtempSync(path.join(tmpdir(), 'gate-cwd-'))
    mkdirSync(path.join(cwd, '.github'), { recursive: true })
    const events = []
    const progress = (stage, state) => { if (state !== 'output') events.push(`${stage}:${state}`) }
    const holdSlot = vi.fn(async () => { events.push('HOLD'); return { held: true, release: async () => {} } })
    const exec = vi.fn(async () => ({ stdout: '', stderr: '' }))
    const cache = { seed: async () => {}, store: async () => {} }
    try {
      await _defaultRunTests(cwd, exec, progress, async () => [], cache, null, holdSlot)
    } catch { /* no real checks in an empty dir: only the order matters */ }
    const i = events.indexOf('slot:running'), h = events.indexOf('HOLD'), d = events.indexOf('slot:done')
    expect(i).toBeGreaterThanOrEqual(0)
    expect(i).toBeLessThan(h)
    expect(h).toBeLessThan(d)
    const t = events.indexOf('tests:running')
    if (t >= 0) expect(d).toBeLessThan(t)
    rmSync(cwd, { recursive: true, force: true })
  })
})

describe('mergePr end to end: a long slot wait is not GATE_INFRA', () => {
  const PUSHED = 'd'.repeat(40)
  const gh = () => vi.fn(async (cmd, args) => {
    const key = args.join(' ')
    if (key.includes('statusCheckRollup')) return { stdout: JSON.stringify({ headRefOid: PUSHED, statusCheckRollup: [{ __typename: 'CheckRun', name: 'Rules', status: 'COMPLETED', conclusion: 'SUCCESS', completedAt: '2026-12-10T00:00:00Z' }] }), stderr: '' }
    if (key.includes('mergeable')) return { stdout: JSON.stringify({ mergeable: 'MERGEABLE' }), stderr: '' }
    return { stdout: '{}', stderr: '' }
  })
  const gate = () => vi.fn(async () => ({ gate: true, behind: true, shared: ['x.js'], headRefName: 'pipeline/x', body: 'Closes #5' }))
  const idle = { id: 'mac-mini-1', load: 1.2, cores: 10, busy: false }

  it('waits 120 ms in the slot line, tests for 20 ms, limit 60 ms: merged', async () => {
    const retest = vi.fn(async (h, e, r, rt, b, rc, s, report) => {
      report('slot', 'running'); await later(120); report('slot', 'done')
      report('tests', 'running'); await later(20); report('tests', 'done')
      return { ok: true, sha: PUSHED }
    })
    const r = await mergePr('https://github.com/G-Eskayo/marvin/pull/559', gh(), noop, noop, gate(), retest, vi.fn(), vi.fn(),
      { gateTimeoutMs: 60, loadNow: () => idle, requiredChecks: () => ['Rules'] })
    expect(r.merged).toBe(true)
  })

  it('the same tests hanging after the slot is held: still cut off as before', async () => {
    const retest = vi.fn(async (h, e, r, rt, b, rc, s, report) => {
      report('slot', 'running'); await later(30); report('slot', 'done')
      report('tests', 'running'); return new Promise(() => {})
    })
    await expect(mergePr('https://github.com/G-Eskayo/marvin/pull/559', gh(), noop, noop, gate(), retest, vi.fn(), vi.fn(),
      { gateTimeoutMs: 40, loadNow: () => idle, requiredChecks: () => ['Rules'] }))
      .rejects.toMatchObject({ payload: { code: 'GATE_INFRA' } })
  })
})

import { summarizeGateFailure } from '../webhook-server/failure.js'
describe('a slot that never freed is the machine, never the PR', () => {
  it('the slot cut-off is GATE_INFRA with a cause in plain words, so nothing is sent back for rework', async () => {
    const r = await withGateTimeout(new Promise(() => {}), 5, () => ({ extendMs: 0 }), noop, noop, () => 1e12, 10)
    const s = summarizeGateFailure(r.reason, { where: 'Mac mini' })
    expect(s.code).toBe('GATE_INFRA')
    expect(s.cause).toMatch(/test slot stayed busy/)
  })
})
