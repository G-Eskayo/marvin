import { describe, it, expect, vi } from 'vitest'
import { mainStateFrom, healthCountsFor, MAIN_CI_SILENT_MS } from '../webhook-server/merge_order.js'
import { createQueueLoader, fetchMainCi, fetchMainCiStatus } from '../webhook-server/merge_facts.js'
import { engineRepo } from '../electron/main/instance.js'

// 2026-11-02: every queued PR waited on "main is red" because the Mini's local health check from 10-31 (commit
// 4af4de63) still said red, while GitHub's CI on main's current commit was green. 2026-12-02 (marvin#1094): even a
// local check on the CURRENT commit held the queue while CI was green. GitHub CI is the one judge of main; the local
// check is display-only, and stands in only after CI has been silent on main's head for MAIN_CI_SILENT_MS.
const OLD = { sha: '4af4de63', ok: false, failed: ['lib/tests/test_playbooks.py::x'] }
const HEAD = '83fd1b46aaaabbbbccccddddeeeeffff00001111'
const NOW = Date.parse('2026-12-02T12:00:00Z')
const ago = (ms) => new Date(NOW - ms).toISOString()

describe('healthCountsFor: a local check matches only main\'s current commit', () => {
  it('unknown head, missing sha, or a too-short sha: the local check is ignored', () => {
    expect(mainStateFrom({ health: OLD }).healthRed).toBe(false)
    expect(healthCountsFor({ ok: false }, HEAD)).toBe(false)
    expect(healthCountsFor({ ok: false, sha: '83f' }, HEAD)).toBe(false)
    expect(healthCountsFor(null, HEAD)).toBe(false)
  })
  it('an old red check is not even reported', () => {
    expect(mainStateFrom({ health: OLD, headSha: HEAD }).healthRed).toBe(false)
  })
})

describe('mainStateFrom: GitHub CI is the one judge of main', () => {
  const localRed = { ...OLD, sha: '83fd1b46' }
  it('the Dec-2 deadlock: local red on the current commit, CI passing -> main is NOT red; healthRed shown only', () => {
    const m = mainStateFrom({ health: localRed, headSha: HEAD, mainCi: 'passing', now: NOW })
    expect(m.healthRed).toBe(true)
    expect(m.red).toBe(false)
    expect(m.pending).toBe(false)
    expect(mainStateFrom({ health: { ...OLD, sha: HEAD }, headSha: HEAD.slice(0, 8), mainCi: 'passing' }).red).toBe(false)
  })
  it('local red on the current commit and CI not read (null): not red either', () => {
    expect(mainStateFrom({ health: localRed, headSha: HEAD, mainCi: null }).red).toBe(false)
  })
  it('CI failing on main (a cancelled run included) -> red', () => {
    expect(mainStateFrom({ headSha: HEAD, mainCi: 'failing' }).red).toBe(true)
  })
  it('CI\'s main-red ticket makes main red whatever CI and the local check say', () => {
    const issues = [{ number: 992, title: 'Main is red at abc: fix forward', labels: ['bug', 'main-red', 'priority:p0'] }]
    expect(mainStateFrom({ issues, health: { ok: true, sha: HEAD }, headSha: HEAD, mainCi: 'passing' }).red).toBe(true)
    const noLabel = [{ number: 993, title: 'Main is red', labels: ['bug', 'priority:p0'] }]
    expect(mainStateFrom({ issues: noLabel, headSha: HEAD, mainCi: 'passing' }).red).toBe(false)
  })
  it('GitHub unreachable -> pending (waits with a reason), never red, never green', () => {
    const m = mainStateFrom({ health: localRed, headSha: HEAD, mainCi: 'unreachable', now: NOW })
    expect(m.red).toBe(false)
    expect(m.pending).toBe(true)
  })
  it('CI pending or silent (no checks yet) on a fresh head -> pending', () => {
    for (const ci of ['pending', 'none']) {
      const m = mainStateFrom({ headSha: HEAD, mainCi: ci, ciSince: ago(10 * 60 * 1000), now: NOW })
      expect(m.pending).toBe(true)
      expect(m.red).toBe(false)
    }
  })
  it('the silent-CI deadline is 90 minutes (Decision A)', () => {
    expect(MAIN_CI_SILENT_MS).toBe(90 * 60 * 1000)
  })
  it('CI silent past the deadline: the wait ends; a matching local failure stands in as red', () => {
    for (const ci of ['pending', 'none']) {
      const quiet = mainStateFrom({ headSha: HEAD, mainCi: ci, ciSince: ago(MAIN_CI_SILENT_MS + 1), now: NOW })
      expect(quiet).toMatchObject({ pending: false, red: false, ciSilent: true })
      const standIn = mainStateFrom({ health: localRed, headSha: HEAD, mainCi: ci, ciSince: ago(MAIN_CI_SILENT_MS + 1), now: NOW })
      expect(standIn).toMatchObject({ pending: false, red: true, ciSilent: true })
    }
  })
  it('the deadline is reported so the queue can wake itself then', () => {
    const m = mainStateFrom({ headSha: HEAD, mainCi: 'none', ciSince: ago(60 * 1000), now: NOW })
    expect(m.ciDeadlineAt).toBe(NOW - 60 * 1000 + MAIN_CI_SILENT_MS)
    expect(mainStateFrom({ headSha: HEAD, mainCi: 'passing', ciSince: ago(60 * 1000), now: NOW }).ciDeadlineAt).toBeNull()
  })
  it('a garbage ciSince never ends the wait early', () => {
    expect(mainStateFrom({ headSha: HEAD, mainCi: 'none', ciSince: 'not a date', now: NOW }).pending).toBe(true)
  })
})

describe('fetchMainCiStatus reads main\'s head check-runs', () => {
  const run = (name, status, conclusion, completed_at = null) => JSON.stringify({ name, status, conclusion, completed_at })
  const ex = (stdout) => vi.fn(async () => ({ stdout }))
  it('several pages (one JSON object per line), one failure among 120 successes -> failing', async () => {
    const lines = Array.from({ length: 120 }, (_, i) => run(i === 77 ? 'Rules' : 'Python tests', 'completed', i === 77 ? 'failure' : 'success'))
    const out = await fetchMainCiStatus(ex(lines.join('\n') + '\n'), 'o/r', HEAD, { required: ['Rules', 'Python tests'] })
    expect(out.state).toBe('failing')
    expect(out.failing).toEqual(['Rules'])
  })
  it('runs from two pages, one per line, parse as one list', async () => {
    const out = await fetchMainCiStatus(ex(`${run('Rules', 'completed', 'success')}\n${run('Python tests', 'in_progress', null)}\n`), 'o/r', HEAD, { required: [] })
    expect(out.state).toBe('pending')
  })
  it('a run on main cancelled before any runner started it leaves main untested: pending, never green (marvin#1021)', async () => {
    const out = await fetchMainCiStatus(ex(run('Rules', 'completed', 'cancelled')), 'o/r', HEAD, { required: ['Rules'] })
    expect(out.state).toBe('pending')
    expect(out.failing).toEqual([])
    expect(out.pending).toEqual(['Rules'])
  })
  it('a cancelled run on main that started then was cancelled is failing', async () => {
    const run_cancelled_started = JSON.stringify({ name: 'Rules', status: 'completed', conclusion: 'cancelled', startedAt: '2026-10-21T05:58:02Z', completedAt: '2026-10-21T05:58:50Z' })
    const out = await fetchMainCiStatus(ex(run_cancelled_started), 'o/r', HEAD, { required: ['Rules'] })
    expect(out.state).toBe('failing')
  })
  it('only the required checks count: an optional check failing on main does not make it red', async () => {
    const out = await fetchMainCiStatus(ex([run('Rules', 'completed', 'success'), run('Nightly extras', 'completed', 'failure')].join('\n')), 'o/r', HEAD, { required: ['Rules'] })
    expect(out.state).toBe('passing')
  })
  it('no required-check list readable: every check counts (never fewer than branch protection)', async () => {
    const out = await fetchMainCiStatus(ex(run('Anything', 'completed', 'failure')), 'o/r', HEAD, { required: [] })
    expect(out.state).toBe('failing')
  })
  it('no check-runs yet -> none', async () => {
    expect((await fetchMainCiStatus(ex(''), 'o/r', HEAD, { required: ['Rules'] })).state).toBe('none')
  })
  it('malformed output or a failing gh call throws, so the caller says unreachable instead of guessing', async () => {
    await expect(fetchMainCiStatus(ex('{"name": "Rules", "sta'), 'o/r', HEAD, { required: [] })).rejects.toThrow()
    await expect(fetchMainCiStatus(vi.fn(async () => { throw new Error('rate limited') }), 'o/r', HEAD, { required: [] })).rejects.toThrow()
  })
  it('the check-runs read is for the exact head it was given', async () => {
    const e = ex('')
    await fetchMainCiStatus(e, 'o/r', HEAD, { required: [] })
    expect(e.mock.calls[0][1]).toContain(`repos/o/r/commits/${HEAD}/check-runs`)
  })
  it('test 10: a check with conclusion but status not completed, with completedAt -> done', async () => {
    const out = await fetchMainCiStatus(ex(run('build', 'in_progress', 'success', '2026-12-02T12:00:00Z')), 'o/r', HEAD, { required: ['build'] })
    expect(out.state).toBe('passing')
  })
  it('test 11: REST payload with null completed_at and status not completed -> stays pending, not incorrectly finished', async () => {
    const out = await fetchMainCiStatus(ex(run('build', 'in_progress', 'success', null)), 'o/r', HEAD, { required: ['build'] })
    expect(out.state).toBe('pending')
  })
  it('test 12: 120 runs with one failure that has the edge case condition (conclusion but status not completed)', async () => {
    const lines = Array.from({ length: 120 }, (_, i) => run(i === 77 ? 'Rules' : 'Python tests', i === 77 ? 'in_progress' : 'completed', i === 77 ? 'failure' : 'success', i === 77 ? '2026-12-02T12:00:00Z' : null))
    const out = await fetchMainCiStatus(ex(lines.join('\n') + '\n'), 'o/r', HEAD, { required: ['Rules', 'Python tests'] })
    expect(out.state).toBe('failing')
    expect(out.failing).toEqual(['Rules'])
  })
})

describe('the queue loader reads main\'s current commit and its CI from GitHub', () => {
  const repo = engineRepo()
  const runs = (conclusion) => JSON.stringify({ name: 'Rules', status: 'completed', conclusion })
  const exec = ({ head = HEAD, date = '2026-12-02T11:00:00Z', checks = runs('success') } = {}) => vi.fn(async (cmd, args) => {
    if (args[0] === 'api' && String(args[1]).endsWith('/check-runs')) { if (checks instanceof Error) throw checks; return { stdout: checks } }
    if (args[0] === 'api') { if (head instanceof Error) throw head; return { stdout: `${head} ${date}\n` } }
    return { stdout: '[]' }
  })
  const make = (e, health = () => ({ ...OLD, sha: HEAD })) => createQueueLoader({ exec: e, unbuilt: () => new Set(), baseOf: async () => 'main', health, repairs: () => ({}), rebase: () => ({}), required: () => ['Rules'] })
  it('CI green and the local check red on the same commit: main is green (Dec-2 regression)', async () => {
    const { mainState } = await make(exec())(repo)
    expect(mainState).toMatchObject({ red: false, pending: false, healthRed: true, mainCi: 'passing', headSha: HEAD })
  })
  it('CI failing on the head: red', async () => {
    expect((await make(exec({ checks: runs('failure') }))(repo)).mainState.red).toBe(true)
  })
  it('GitHub not answering for the head: unreachable and waiting, never a guess', async () => {
    const { mainState } = await make(exec({ head: new Error('rate limited') }))(repo)
    expect(mainState).toMatchObject({ red: false, pending: true, mainCi: 'unreachable' })
  })
  it('GitHub not answering for the check-runs: unreachable and waiting, never "unknown = proceed"', async () => {
    const { mainState } = await make(exec({ checks: new Error('HTTP 502') }))(repo)
    expect(mainState).toMatchObject({ red: false, pending: true, mainCi: 'unreachable' })
  })
  it('the head commit\'s date starts the silent-CI clock', async () => {
    const date = new Date(Date.now() - 60_000).toISOString().replace(/\.\d+Z$/, 'Z')
    const { mainState } = await make(exec({ checks: '', date }))(repo)
    expect(mainState).toMatchObject({ mainCi: 'none', pending: true })
    expect(mainState.ciDeadlineAt).toBe(Date.parse(date) + MAIN_CI_SILENT_MS)
  })
})

// marvin#1658: a failed check on main is re-run once before main counts as red (.github/workflows/main-rerun.yml).
// While that re-run is in flight the queue waits as for any pending CI, and says why: "main: re-running a failed check".
// GitHub's default check-runs read gives only each check's latest run; an earlier failed run of a check that is now
// running again is what marks a re-run, read with ?filter=all only while main is pending.
describe('a re-run of a failed check on main is shown as such', () => {
  const run = (name, status, conclusion) => JSON.stringify({ name, status, conclusion, completed_at: conclusion ? '2026-12-11T10:00:00Z' : null })
  const exec = ({ latest, all }) => vi.fn(async (cmd, args) => {
    if (String(args[1]).endsWith('?filter=all')) { if (all instanceof Error) throw all; return { stdout: all } }
    return { stdout: latest }
  })
  const pendingNow = run('Python tests', 'in_progress', null)
  it('pending now, failed earlier on the same commit -> rerunning', async () => {
    const e = exec({ latest: pendingNow, all: [pendingNow, run('Python tests', 'completed', 'failure')].join('\n') })
    const out = await fetchMainCi(e, 'o/r', HEAD, { required: ['Python tests'] })
    expect(out).toMatchObject({ state: 'pending', rerunning: true })
    expect(e.mock.calls[1][1][1]).toBe(`repos/o/r/commits/${HEAD}/check-runs?filter=all`)
  })
  it('pending for the first time -> not a re-run', async () => {
    const out = await fetchMainCi(exec({ latest: pendingNow, all: pendingNow }), 'o/r', HEAD, { required: [] })
    expect(out).toMatchObject({ state: 'pending', rerunning: false })
  })
  it('an earlier failure of a check that is NOT running again is no re-run', async () => {
    const all = [pendingNow, run('Rules', 'completed', 'failure')].join('\n')
    expect((await fetchMainCi(exec({ latest: pendingNow, all }), 'o/r', HEAD, { required: [] })).rerunning).toBe(false)
  })
  it('only the required checks count for a re-run too', async () => {
    const opt = run('Nightly extras', 'in_progress', null)
    const all = [opt, run('Nightly extras', 'completed', 'failure')].join('\n')
    const out = await fetchMainCi(exec({ latest: [opt, run('Rules', 'completed', 'success')].join('\n'), all }), 'o/r', HEAD, { required: ['Rules'] })
    expect(out.rerunning).toBe(false)
  })
  it('passing or failing main reads GitHub once: the second read is only for a pending main', async () => {
    for (const latest of [run('Rules', 'completed', 'success'), run('Rules', 'completed', 'failure')]) {
      const e = exec({ latest, all: '' })
      expect((await fetchMainCi(e, 'o/r', HEAD, { required: [] })).rerunning).toBe(false)
      expect(e).toHaveBeenCalledTimes(1)
    }
  })
  it('the second read failing or garbled: still pending, never a guess either way', async () => {
    for (const all of [new Error('HTTP 502'), '{"name": "Py']) {
      const out = await fetchMainCi(exec({ latest: pendingNow, all }), 'o/r', HEAD, { required: [] })
      expect(out).toMatchObject({ state: 'pending', rerunning: false })
    }
  })
  it('mainStateFrom: a re-run waits like pending CI, never red, and names the re-run', async () => {
    const { mergeOrder } = await import('../webhook-server/merge_order.js')
    const main = mainStateFrom({ mainCi: 'pending', rerunning: true, ciSince: new Date().toISOString() })
    expect(main).toMatchObject({ red: false, pending: true, rerunning: true })
    const out = mergeOrder([{ url: 'https://github.com/o/r/pull/1', number: 1, headRefOid: 'a', mergeable: 'MERGEABLE', body: '' }], main, { items: [{ url: 'https://github.com/o/r/pull/1', approvedAt: 1 }] })
    expect(out.entries['https://github.com/o/r/pull/1'].reason).toBe('main: re-running a failed check')
  })
  it('rerunning only means anything while main is pending', () => {
    expect(mainStateFrom({ mainCi: 'failing', rerunning: true }).rerunning).toBe(false)
    expect(mainStateFrom({ mainCi: 'passing', rerunning: true }).rerunning).toBe(false)
  })
  it('the queue loader threads the re-run into main\'s state', async () => {
    const e = vi.fn(async (cmd, args) => {
      if (String(args[1]).endsWith('?filter=all')) return { stdout: [run('Rules', 'in_progress', null), run('Rules', 'completed', 'failure')].join('\n') }
      if (String(args[1]).endsWith('/check-runs')) return { stdout: run('Rules', 'in_progress', null) }
      if (args[0] === 'api') return { stdout: `${HEAD} ${new Date().toISOString()}\n` }
      return { stdout: '[]' }
    })
    const load = createQueueLoader({ exec: e, unbuilt: () => new Set(), baseOf: async () => 'main', health: () => null, repairs: () => ({}), rebase: () => ({}), required: () => ['Rules'] })
    expect((await load(engineRepo())).mainState).toMatchObject({ pending: true, red: false, rerunning: true })
  })
})
