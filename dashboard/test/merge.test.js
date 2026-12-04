import os from 'os'
import { describe, it, expect, vi } from 'vitest'

// mergePr()'s new stage-recording calls write real files under
// ~/.claude/logs/ticket-stages/<n>.json by default -- found live
// 2026-10-01: these tests' fixture PR bodies reference real-looking
// ticket numbers (e.g. #5), and ran unmocked they wrote real files.
// Mocked at the module level (not per-call-site) since mergePr is called
// with positional args throughout this file and recordStageFn is the
// last of eight.
vi.mock('../webhook-server/ticket_stages.js', () => ({ recordStage: vi.fn() }))
// Likewise the approve-failure log (shared with lib/failure_breaker.py): never write the
// real ~/.claude/logs/pipeline-failures.jsonl from a test.
vi.mock('../webhook-server/failure_log.js', () => ({ recordFailure: vi.fn() }))
// #225: the post-merge rebase runs after every merged test PR; its results must never land in the real status file.
vi.mock('../webhook-server/rebase_status.js', () => ({ writeRebaseStatus: vi.fn(), readRebaseStatus: vi.fn(() => ({})) }))
// marvin #374's image gate asks GitHub for the PR's files and body, which these fakes don't answer (it fails closed).
// Its own tests, including mergePr refusing a UI change with no image, are in ui_evidence.test.js.
vi.mock('../webhook-server/ui_evidence.js', () => ({ assertUiEvidence: vi.fn(async () => {}) }))
// Same for the decisions gate (its own tests are in decisions.test.js).
vi.mock('../webhook-server/decisions_gate.js', () => ({ assertDecisions: vi.fn(async () => {}) }))
// Same for the owner decisions gate (marvin#1261).
vi.mock('../webhook-server/owner_decisions_gate.js', () => ({ assertOwnerDecisionsBuilt: vi.fn(async () => {}) }))
// Versioning (changelog) is tested separately; mock it here to avoid needing real git repos in merge tests.
vi.mock('../webhook-server/changelog.js', () => ({ applyVersionBump: vi.fn().mockResolvedValue(undefined) }))

import { execFile, execFileSync } from 'child_process'
import { promisify } from 'util'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import {
  mergePr,
  triggerRebuildIfDashboardChanged,
  triggerTicketPipeline,
  triggerDiskCleanup,
  triggerAfterMerge,
  isBehindMain,
  rebaseAndRetest,
  freeDiskBytes,
  MIN_GATE_FREE_BYTES,
  defaultGateContext,
  _defaultRunTests,
  execWithGroupTimeout,
  assertTargetsBase,
  assertNotSentBack,
  rerunFailingTests
} from '../webhook-server/merge.js'
import { summarizeGateFailure } from '../webhook-server/failure.js'
import { MergeFailure, refusal, summarizeGateFailure } from '../webhook-server/failure.js'

const realExec = promisify(execFile)

// mergePr's rebuild/redispatch defaults are the real fire-and-forget
// triggers -- every test that reaches past the URL check must override
// both, or it'll spawn a real subprocess (a real npm build, a real
// ticket_pipeline.py run) during the test suite.
function noopRebuild() {
  return Promise.resolve()
}
function noopRedispatch() {}

// Wrapper for exec mocks that handles code review and owner decisions gate Python calls.
// By default, all PRs pass code review (clean) and have no owner decisions. Tests can override.
function execWithCodeReviewDefaults(innerMockFn) {
  return vi.fn(async (cmd, args, ...rest) => {
    if (String(cmd).endsWith('/python') && Array.isArray(args)) {
      if (args.some(a => a && a.includes('review'))) {
        // Code review gate Python call: return clean by default
        return Promise.resolve({ stdout: JSON.stringify({ clean: true, findings: [] }), stderr: '' })
      }
      if (args.some(a => a && a.includes('owner_decisions')) && args.includes('status')) {
        // Owner decisions status check: return no decisions by default
        return Promise.resolve({ stdout: JSON.stringify({ has_decisions: false }), stderr: '' })
      }
    }
    // Forward to the inner mock
    return innerMockFn(cmd, args, ...rest)
  })
}

// A gh whose merge is refused as a conflict and which, asked, confirms the PR really is CONFLICTING.
const ghConflicting = () => vi.fn(async (cmd, args) => {
  if (args[0] === 'pr' && args[1] === 'merge') throw new Error('merge conflict')
  if (args.includes('mergeable')) return { stdout: JSON.stringify({ mergeable: 'CONFLICTING' }), stderr: '' }
  return { stdout: '', stderr: '' }
})

describe('mergePr', () => {
  it('rejects a non-GitHub URL without calling exec', async () => {
    const exec = vi.fn()
    await expect(mergePr('not-a-url', exec)).rejects.toThrow('Not a GitHub PR URL')
    expect(exec).not.toHaveBeenCalled()
  })

  it('rejects a non-string input without throwing a different error', async () => {
    const exec = vi.fn()
    await expect(mergePr(undefined, exec)).rejects.toThrow('Not a GitHub PR URL')
    expect(exec).not.toHaveBeenCalled()
  })

  it('calls gh pr merge with the exact URL for a valid GitHub PR link', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    await mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch)
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'merge', 'https://github.com/G-Eskayo/marvin/pull/71', '--merge'])
  })

  it('propagates a failure from the underlying gh call', async () => {
    const exec = execWithCodeReviewDefaults(ghConflicting())
    await expect(mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec)).rejects.toThrow('merge conflict')
  })

  it('checks for a dashboard rebuild after a successful merge', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const rebuild = vi.fn().mockResolvedValue(undefined)
    await mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, rebuild, noopRedispatch)
    expect(rebuild).toHaveBeenCalledWith('https://github.com/G-Eskayo/marvin/pull/71', exec)
  })

  it('triggers a ticket-pipeline redispatch after a successful merge, regardless of what was touched', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const redispatch = vi.fn()
    await mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, redispatch, undefined, undefined, undefined, undefined,
      { rebaseOpen: vi.fn().mockResolvedValue([]) })
    await vi.waitFor(() => expect(redispatch).toHaveBeenCalledTimes(1))
  })

  // #225 (overlap rule): the other open PRs are conflict-checked against the new main first (no tests, no pushes), and only then does the pipeline scan run, because
  // that scan sends every PR GitHub calls conflicting back for a full rebuild.
  it('after a merge, rebases the other open PRs, then redispatches; the merge itself does not wait for them', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const order = []
    let finishRebases
    const rebaseOpen = vi.fn(() => new Promise((r) => { finishRebases = () => { order.push('rebased'); r([]) } }))
    const redispatch = vi.fn(() => order.push('redispatch'))
    const result = await mergePr('https://github.com/G-Eskayo/marvin/pull/72', exec, noopRebuild, redispatch, undefined, undefined, undefined, undefined, { rebaseOpen })
    expect(result.merged).toBe(true)
    await vi.waitFor(() => expect(rebaseOpen).toHaveBeenCalledWith(expect.objectContaining({ repo: 'G-Eskayo/marvin', mergedPrUrl: 'https://github.com/G-Eskayo/marvin/pull/72', base: 'main' })))
    expect(redispatch).not.toHaveBeenCalled()
    finishRebases()
    await vi.waitFor(() => expect(order).toEqual(['rebased', 'redispatch']))
  })

  it('a failing post-merge rebase still redispatches', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const redispatch = vi.fn()
    await mergePr('https://github.com/G-Eskayo/marvin/pull/73', exec, noopRebuild, redispatch, undefined, undefined, undefined, undefined,
      { rebaseOpen: vi.fn().mockRejectedValue(new Error('boom')) })
    await vi.waitFor(() => expect(redispatch).toHaveBeenCalledTimes(1))
  })

  it('does not trigger a redispatch when the merge itself fails', async () => {
    const exec = execWithCodeReviewDefaults(ghConflicting())
    const redispatch = vi.fn()
    await expect(mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, redispatch)).rejects.toThrow()
    expect(redispatch).not.toHaveBeenCalled()
  })

  // 2026-10-09: the overlap rule's "behind but no shared files" path recorded a status the stage log rejects
  // ('skipped'), which threw and failed every such Approve (#257). Recorded through the REAL stage log here.
  it('a behind PR with no shared files merges, and only records statuses the stage log accepts', async () => {
    // This file mocks ticket_stages.js, so apply the real rule here: the live webhook threw on anything else.
    const ACCEPTED = new Set(['started', 'passed', 'failed'])
    const calls = []
    const strictStage = (n, stage, status) => {
      if (!ACCEPTED.has(status)) throw new Error(`unknown status: ${status}`)
      calls.push([stage, status])
    }
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: false, behind: true, shared: [], headRefName: 'pipeline/x', body: 'Closes G-Eskayo/marvin#5' })
    const result = await mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch, shouldGateMerge, vi.fn(), vi.fn(), strictStage)
    expect(result.merged).toBe(true)
    expect(calls).toContainEqual(['gate', 'passed'])
  })

  // G-Eskayo/marvin#91 -- ADR 0026's merge-time gate.
  it('skips the gate and merges directly when the branch is already up to date', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: false, headRefName: 'some-branch', body: '' })
    const rebaseAndRetestFn = vi.fn()

    const result = await mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch, shouldGateMerge, rebaseAndRetestFn)

    expect(rebaseAndRetestFn).not.toHaveBeenCalled()
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'merge', 'https://github.com/G-Eskayo/marvin/pull/71', '--merge'])
    expect(result).toEqual({ merged: true, reengaged: false, reason: null })
  })

  it('rebases and still merges when behind main but the retest passes', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/g-eskayo/marvin#5', body: 'Closes G-Eskayo/marvin#5' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true })
    const reengage = vi.fn()

    const result = await mergePr(
      'https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch, shouldGateMerge, rebaseAndRetestFn, reengage
    )

    // marvin's gate finishes a rebase whose only conflicts are its generated files (#225)
    // the gate's own exec (gateExec: its abort signal, no per-command limit), wrapping this one
    expect(rebaseAndRetestFn).toHaveBeenCalledWith('pipeline/g-eskayo/marvin#5', expect.any(Function), expect.any(String), expect.any(Function), 'main', expect.any(Function), null, expect.any(Function), undefined, null, rerunFailingTests)
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'merge', 'https://github.com/G-Eskayo/marvin/pull/71', '--merge'])
    expect(reengage).not.toHaveBeenCalled()
    expect(result).toEqual({ merged: true, reengaged: false, reason: null })
  })

  it('records a stage timeline for a clean gated merge: gate started/passed, merging, versioning, rebuilding, done', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/g-eskayo/marvin#5', body: 'Closes G-Eskayo/marvin#5' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true })
    const recordStageFn = vi.fn()

    await mergePr(
      'https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, rebaseAndRetestFn, vi.fn(), recordStageFn
    )

    const stages = recordStageFn.mock.calls.map(([, stage, status]) => `${stage}:${status}`)
    expect(stages).toEqual(['gate:started', 'gate:passed', 'merging:started', 'merging:passed', 'versioning:started', 'versioning:passed', 'rebuilding:started', 'done:passed'])
    expect(recordStageFn.mock.calls.every(([ticketNumber]) => ticketNumber === '5')).toBe(true)
  })

  it('records gate:failed and nothing after, when the rebase/retest fails (no false merging/done events)', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/g-eskayo/marvin#5', body: 'Closes G-Eskayo/marvin#5' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: false, reason: 'boom' })
    const recordStageFn = vi.fn()

    await mergePr(
      'https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, rebaseAndRetestFn, vi.fn().mockResolvedValue(undefined), recordStageFn
    )

    const stages = recordStageFn.mock.calls.map(([, stage, status]) => `${stage}:${status}`)
    expect(stages).toEqual(['gate:started', 'gate:failed'])
  })

  it('records no stage events at all when the PR has no linked ticket', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: false, headRefName: 'some-branch', body: '' })
    const recordStageFn = vi.fn()

    await mergePr(
      'https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, vi.fn(), vi.fn(), recordStageFn
    )

    expect(recordStageFn).not.toHaveBeenCalled()
  })

  it('routes to re-engagement and does not merge when the rebase or retest fails', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/g-eskayo/marvin#5', body: 'Closes G-Eskayo/marvin#5' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: false, reason: 'Tests failed after rebasing onto main:\n\nboom' })
    const reengage = vi.fn().mockResolvedValue(undefined)
    const rebuild = vi.fn()
    const redispatch = vi.fn()

    const result = await mergePr(
      'https://github.com/G-Eskayo/marvin/pull/71', exec, rebuild, redispatch, shouldGateMerge, rebaseAndRetestFn, reengage
    )

    // Contract changed 2026-10-02: the feedback sent back to the ticket is now a structured,
    // parseable comment (code header, failing test names, capped tail), not the raw wall.
    expect(reengage).toHaveBeenCalledWith(
      expect.objectContaining({
        prUrl: 'https://github.com/G-Eskayo/marvin/pull/71',
        ticketNumber: '5',
        reasons: ['Regression/quality'],
        comment: expect.stringContaining('**Merge gate: GATE_TESTS_FAILED**')
      }),
      exec
    )
    expect(exec).not.toHaveBeenCalledWith('gh', ['pr', 'merge', 'https://github.com/G-Eskayo/marvin/pull/71', '--merge'])
    expect(rebuild).not.toHaveBeenCalled()
    expect(redispatch).not.toHaveBeenCalled()
    expect(result).toMatchObject({ merged: false, reengaged: true, code: 'GATE_TESTS_FAILED', stage: 'gate', action: 'reengage' })
    expect(result.reason).toContain('boom')
  })

  // Approve only checks the PR merges cleanly (2026-10-09). Code review runs in the build loop before the PR
  // opens (sandbox_orchestration.execute_ticket), so Approve never calls it: a review that would find issues,
  // or one that can't even run, must not stop or send back a PR Gil approved.
  it.each([
    ['would find issues', () => Promise.resolve({ stdout: JSON.stringify({ clean: false, findings: ['x.py:1 — bug'] }), stderr: '' })],
    ['cannot run', () => { throw new Error('spawn python ENOENT') }],
  ])('Approve never runs the code review (a review that %s changes nothing)', async (_label, review) => {
    let reviewCalled = false
    const exec = vi.fn((cmd, args) => {
      if (String(cmd).endsWith('python') && args.some((a) => String(a).includes('code_review_gate'))) {
        reviewCalled = true
        return review()
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: false, headRefName: 'some-branch', body: 'Closes G-Eskayo/marvin#5' })
    const reengage = vi.fn()

    const result = await mergePr('https://github.com/G-Eskayo/marvin/pull/71', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, vi.fn(), reengage)

    expect(reviewCalled).toBe(false)
    expect(reengage).not.toHaveBeenCalled()
    expect(result.merged).toBe(true)
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'merge', 'https://github.com/G-Eskayo/marvin/pull/71', '--merge'])
  })
})

describe('triggerRebuildIfDashboardChanged', () => {
  it('does nothing when the PR touched no dashboard files', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: 'skills/paper-dive/foo.py\nCONTEXT.md\n', stderr: '' })
    // Should resolve cleanly without attempting to spawn a real script.
    await expect(triggerRebuildIfDashboardChanged('https://github.com/G-Eskayo/marvin/pull/1', exec)).resolves.toBeUndefined()
  })

  it('does not throw when the gh pr view call fails', async () => {
    const exec = vi.fn().mockRejectedValue(new Error('not found'))
    await expect(triggerRebuildIfDashboardChanged('https://github.com/G-Eskayo/marvin/pull/1', exec)).resolves.toBeUndefined()
  })

  it('queries gh pr view for the files touched by the PR', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: 'CONTEXT.md\n', stderr: '' })
    await triggerRebuildIfDashboardChanged('https://github.com/G-Eskayo/marvin/pull/1', exec)
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'view', 'https://github.com/G-Eskayo/marvin/pull/1', '--json', 'files', '--jq', '.files[].path'])
  })

  it('spawns the rebuild script, detached, when a dashboard file was touched', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: 'dashboard/src/App.jsx\n', stderr: '' })
    const unref = vi.fn()
    const spawnFn = vi.fn().mockReturnValue({ unref })
    await triggerRebuildIfDashboardChanged('https://github.com/G-Eskayo/marvin/pull/1', exec, spawnFn)
    expect(spawnFn).toHaveBeenCalledTimes(1)
    const [scriptPath, args, opts] = spawnFn.mock.calls[0]
    expect(scriptPath).toMatch(/scripts\/rebuild_and_install\.sh$/)
    expect(args).toEqual([])
    expect(opts).toMatchObject({ detached: true, stdio: 'ignore' })
    expect(unref).toHaveBeenCalled()
  })

  it('does not spawn when no touched file is under dashboard/', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: 'skills/paper-dive/foo.py\n', stderr: '' })
    const spawnFn = vi.fn()
    await triggerRebuildIfDashboardChanged('https://github.com/G-Eskayo/marvin/pull/1', exec, spawnFn)
    expect(spawnFn).not.toHaveBeenCalled()
  })
})

describe('triggerTicketPipeline', () => {
  it('spawns ticket_pipeline.py detached, unconditionally', () => {
    const unref = vi.fn()
    const spawnFn = vi.fn().mockReturnValue({ unref })
    triggerTicketPipeline(spawnFn)
    expect(spawnFn).toHaveBeenCalledTimes(1)
    const [pythonPath, args, opts] = spawnFn.mock.calls[0]
    expect(pythonPath).toMatch(/venv\/bin\/python$/)
    expect(args).toHaveLength(1)
    expect(args[0]).toMatch(/lib\/ticket_pipeline\.py$/)
    expect(opts).toMatchObject({ detached: true, stdio: 'ignore' })
    expect(unref).toHaveBeenCalled()
  })
})

// marvin#765: each merge also removes merged PRs' worktrees on every Mac (lib/disk_triggers.py after-merge), so
// the space comes back when the work ends, not at the next daily sweep.
describe('triggerDiskCleanup', () => {
  it('spawns disk_triggers.py after-merge detached', () => {
    const unref = vi.fn()
    const spawnFn = vi.fn().mockReturnValue({ unref })
    triggerDiskCleanup(spawnFn)
    expect(spawnFn).toHaveBeenCalledTimes(1)
    const [pythonPath, args, opts] = spawnFn.mock.calls[0]
    expect(pythonPath).toMatch(/venv\/bin\/python$/)
    expect(args[0]).toMatch(/lib\/disk_triggers\.py$/)
    expect(args.slice(1)).toEqual(['after-merge'])
    expect(opts).toMatchObject({ detached: true, stdio: 'ignore' })
    expect(unref).toHaveBeenCalled()
  })
})

describe('triggerAfterMerge (the default redispatch)', () => {
  it('starts the pipeline scan and the disk cleanup, and one failing to start never stops the other', () => {
    const unref = vi.fn()
    const spawnFn = vi.fn().mockImplementationOnce(() => { throw new Error('spawn EAGAIN') }).mockReturnValue({ unref })
    triggerAfterMerge(spawnFn)
    const scripts = spawnFn.mock.calls.map(([, args]) => args[0])
    expect(scripts.some((s) => /ticket_pipeline\.py$/.test(s))).toBe(true)
    expect(scripts.some((s) => /disk_triggers\.py$/.test(s))).toBe(true)
  })
})

// Real git fixtures (a bare "origin" + a local clone standing in for
// merge.js's REPO_PATH) -- what's under test here is actual git rebase/
// fetch/worktree behavior, not something worth mocking away. Only the
// "run the test suite" step is faked (no real pytest/vitest environment
// inside a throwaway fixture repo).
function sh(cmd, args, cwd) {
  return execFileSync(cmd, args, { cwd, encoding: 'utf-8' })
}

function makeGitFixture() {
  const root = mkdtempSync(path.join(tmpdir(), 'merge-gate-fixture-'))
  const originDir = path.join(root, 'origin.git')
  const repoDir = path.join(root, 'repo')
  sh('git', ['init', '--quiet', '--bare', originDir])
  sh('git', ['clone', '--quiet', originDir, repoDir])
  sh('git', ['config', 'user.email', 'test@test.com'], repoDir)
  sh('git', ['config', 'user.name', 'Test'], repoDir)
  writeFileSync(path.join(repoDir, 'README.md'), 'hello\n')
  sh('git', ['add', '.'], repoDir)
  sh('git', ['commit', '-q', '-m', 'init'], repoDir)
  sh('git', ['branch', '-M', 'main'], repoDir)
  sh('git', ['push', '-u', 'origin', 'main'], repoDir)
  return { root, repoDir }
}

function currentRemoteSha(repoDir, ref) {
  sh('git', ['fetch', 'origin', ref], repoDir)
  return sh('git', ['rev-parse', `origin/${ref}`], repoDir).trim()
}

describe('isBehindMain', () => {
  it('is false when the branch already contains the latest main', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'feature.txt'), 'x\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'feature work'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)

      await expect(isBehindMain('feature', realExec, repoDir)).resolves.toBe(false)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('is true when main has advanced past what the branch was created from', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'feature.txt'), 'x\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'feature work'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)

      sh('git', ['checkout', '-q', 'main'], repoDir)
      writeFileSync(path.join(repoDir, 'main-moved-on.txt'), 'y\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'main moved on'], repoDir)
      sh('git', ['push', 'origin', 'main'], repoDir)

      await expect(isBehindMain('feature', realExec, repoDir)).resolves.toBe(true)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })
})

describe('rebaseAndRetest with generated-file conflict resolution', () => {
  // README.md stands in for a generated file: it conflicts between the branch and main.
  function conflictFixture() {
    const f = makeGitFixture()
    const { repoDir } = f
    sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
    writeFileSync(path.join(repoDir, 'README.md'), 'hello\nfeature line\n')
    sh('git', ['add', '.'], repoDir)
    sh('git', ['commit', '-q', '-m', 'edit on feature'], repoDir)
    sh('git', ['push', '-u', 'origin', 'feature'], repoDir)
    sh('git', ['checkout', '-q', 'main'], repoDir)
    writeFileSync(path.join(repoDir, 'README.md'), 'hello\nmain line\n')
    sh('git', ['add', '.'], repoDir)
    sh('git', ['commit', '-q', '-m', 'edit on main'], repoDir)
    sh('git', ['push', 'origin', 'main'], repoDir)
    return f
  }

  it('lets the resolver finish a conflicted rebase, then retests and pushes', async () => {
    const { root, repoDir } = conflictFixture()
    try {
      const before = currentRemoteSha(repoDir, 'feature')
      const resolve = vi.fn(async (dir) => {
        sh('git', ['checkout', '--ours', '--', 'README.md'], dir)
        sh('git', ['add', 'README.md'], dir)
        await realExec('git', ['rebase', '--continue'], { cwd: dir, env: { ...process.env, GIT_EDITOR: 'true' } })
        return { ok: true }
      })
      const runTests = vi.fn().mockResolvedValue(undefined)
      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', resolve, null, undefined, plentyOfDisk)
      expect(result).toMatchObject({ ok: true })
      expect(resolve).toHaveBeenCalledTimes(1)
      expect(runTests).toHaveBeenCalledTimes(1)
      expect(currentRemoteSha(repoDir, 'feature')).not.toBe(before)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('fails with the resolver\'s reason, pushes nothing and cleans up when it cannot resolve', async () => {
    const { root, repoDir } = conflictFixture()
    try {
      const before = currentRemoteSha(repoDir, 'feature')
      const resolve = vi.fn().mockResolvedValue({ ok: false, reason: 'conflicts in files that are not generated: src.js' })
      const runTests = vi.fn()
      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', resolve, null, undefined, plentyOfDisk)
      expect(result.ok).toBe(false)
      expect(result.reason).toContain('not generated: src.js')
      expect(runTests).not.toHaveBeenCalled()
      expect(currentRemoteSha(repoDir, 'feature')).toBe(before)
      expect(sh('git', ['worktree', 'list'], repoDir)).not.toContain('mr-merge-gate-')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })
})

describe('rebaseAndRetest when GitHub fails the push', () => {
  function featureFixture() {
    const f = makeGitFixture()
    sh('git', ['checkout', '-q', '-b', 'feature'], f.repoDir)
    writeFileSync(path.join(f.repoDir, 'feature.txt'), 'x\n')
    sh('git', ['add', '.'], f.repoDir)
    sh('git', ['commit', '-q', '-m', 'feature work'], f.repoDir)
    sh('git', ['push', '-u', 'origin', 'feature'], f.repoDir)
    sh('git', ['checkout', '-q', 'main'], f.repoDir)
    writeFileSync(path.join(f.repoDir, 'main-moved.txt'), 'y\n')
    sh('git', ['add', '.'], f.repoDir)
    sh('git', ['commit', '-q', '-m', 'main moved'], f.repoDir)
    sh('git', ['push', 'origin', 'main'], f.repoDir)
    return f
  }
  // An exec whose first `fails` pushes die the way GitHub's outage did (remote: Internal Server Error).
  const flakyPush = (fails) => {
    let n = 0
    return async (cmd, args, opts) => {
      if (cmd === 'git' && args[0] === 'push' && n++ < fails) {
        throw Object.assign(new Error('Command failed: git push'), { stderr: 'remote: Internal Server Error' })
      }
      return realExec(cmd, args, opts)
    }
  }

  it('retries the push instead of throwing away the finished retest', async () => {
    const { root, repoDir } = featureFixture()
    try {
      const before = currentRemoteSha(repoDir, 'feature')
      const runTests = vi.fn().mockResolvedValue(undefined)
      const result = await rebaseAndRetest('feature', flakyPush(2), repoDir, runTests, 'main', undefined, async () => {}, undefined, plentyOfDisk)
      expect(result).toMatchObject({ ok: true })
      expect(runTests).toHaveBeenCalledTimes(1)
      expect(currentRemoteSha(repoDir, 'feature')).not.toBe(before)
    } finally { rmSync(root, { recursive: true, force: true }) }
  })

  it('still fails (as an outage, not a bad PR) when GitHub never recovers', async () => {
    const { root, repoDir } = featureFixture()
    try {
      const runTests = vi.fn().mockResolvedValue(undefined)
      await expect(rebaseAndRetest('feature', flakyPush(99), repoDir, runTests, 'main', undefined, async () => {}, undefined, plentyOfDisk))
        .rejects.toMatchObject({ stderr: expect.stringMatching(/Internal Server Error/), attempts: 4 })
    } finally { rmSync(root, { recursive: true, force: true }) }
  })
})

describe('rebaseAndRetest', () => {
  it('rebases, retests, and pushes the rebased branch when everything passes', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'feature.txt'), 'x\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'feature work'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)

      sh('git', ['checkout', '-q', 'main'], repoDir)
      writeFileSync(path.join(repoDir, 'main-moved-on.txt'), 'y\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'main moved on'], repoDir)
      sh('git', ['push', 'origin', 'main'], repoDir)

      const beforeSha = currentRemoteSha(repoDir, 'feature')
      const runTests = vi.fn().mockResolvedValue(undefined)

      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)

      expect(result).toMatchObject({ ok: true })
      expect(runTests).toHaveBeenCalledTimes(1)
      const afterSha = currentRemoteSha(repoDir, 'feature')
      expect(afterSha).not.toBe(beforeSha)
      expect(sh('git', ['worktree', 'list'], repoDir)).not.toContain('mr-merge-gate-')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('does not push and reports the reason when the rebase itself conflicts', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      writeFileSync(path.join(repoDir, 'README.md'), 'hello\nfeature line\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'edit on feature'], repoDir)
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      sh('git', ['checkout', '-q', 'main'], repoDir)
      sh('git', ['reset', '-q', '--hard', 'HEAD~1'], repoDir)
      writeFileSync(path.join(repoDir, 'README.md'), 'hello\nconflicting main line\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'conflicting edit on main'], repoDir)
      sh('git', ['push', '--force', 'origin', 'main'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)

      const beforeSha = currentRemoteSha(repoDir, 'feature')
      const runTests = vi.fn()

      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)

      expect(result.ok).toBe(false)
      expect(result.reason).toContain('Rebase')
      expect(runTests).not.toHaveBeenCalled()
      expect(currentRemoteSha(repoDir, 'feature')).toBe(beforeSha)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('does not push and reports the reason when tests fail after a clean rebase', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'feature.txt'), 'x\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'feature work'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)

      sh('git', ['checkout', '-q', 'main'], repoDir)
      writeFileSync(path.join(repoDir, 'main-moved-on.txt'), 'y\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'main moved on'], repoDir)
      sh('git', ['push', 'origin', 'main'], repoDir)

      const beforeSha = currentRemoteSha(repoDir, 'feature')
      const runTests = vi.fn().mockRejectedValue(new Error('2 tests failed'))

      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)

      expect(result.ok).toBe(false)
      expect(result.reason).toContain('Tests failed')
      expect(currentRemoteSha(repoDir, 'feature')).toBe(beforeSha)
      expect(sh('git', ['worktree', 'list'], repoDir)).not.toContain('mr-merge-gate-')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })
})

// The gate refuses below 5 GB free (MIN_GATE_FREE_BYTES). Tests about other things say how much disk there is, so they
// pass on a full Mac too (#826: they failed on the Mac mini at 4.6 GB free and passed on the MacBook).
const plentyOfDisk = async () => 100 * 1024 ** 3

describe('_defaultRunTests', () => {
  it('installs dashboard dependencies before running the dashboard check', async () => {
    // Found live 2026-10-01 (PR #119's actual merge attempt): a
    // `git worktree add` scratch checkout has no dashboard/node_modules
    // at all, so `npx vitest run` hard-failed with a dependency-
    // resolution error wall that had nothing to do with the PR's own
    // code -- shown to the user as the re-engagement reason, looking
    // like a real test failure when it was really a missing install step.
    const calls = []
    const exec = vi.fn(async (cmd, args, opts) => {
      calls.push({ cmd, args, cwd: opts?.cwd })
      return { stdout: '', stderr: '' }
    })

    await _defaultRunTests('/repo', exec)

    const installIndex = calls.findIndex((c) => c.cwd === '/repo/dashboard' && c.cmd === 'npm' && c.args[0] === 'install')
    const vitestIndex = calls.findIndex((c) => c.cmd === 'bash' && c.args.join(' ') === '.github/run-check.sh dashboard')
    expect(installIndex).toBeGreaterThanOrEqual(0)
    expect(vitestIndex).toBeGreaterThan(installIndex)
  })

  it('#826: installs first, then runs every check the required list gives the gate, through the runner CI uses, in list order', async () => {
    const root = mkdtempSync(path.join(tmpdir(), 'rc-'))
    try {
      mkdirSync(path.join(root, '.github'))
      writeFileSync(path.join(root, '.github', 'required-checks.json'), JSON.stringify({ checks: [
        { id: 'rules', name: 'Rules', command: ['python', 'lib/rules.py'] },
        { id: 'scan', name: 'Secret scan', where: 'ci' },
        { id: 'unit', name: 'Unit', cwd: 'web', install: 'npm', command: ['npx', 'vitest', 'run'], parser: 'vitest' }
      ] }))
      const calls = []
      const exec = vi.fn(async (cmd, args, opts) => { calls.push([cmd, args.join(' '), opts?.cwd, opts?.env]); return { stdout: '', stderr: '' } })
      const cache = { seed: vi.fn(async () => {}), store: vi.fn(async () => {}) }
      await _defaultRunTests(root, exec, undefined, async () => [], cache)
      expect(calls.map(([c, a, cwd]) => `${c} ${a} @${path.relative(root, cwd) || '.'}`)).toEqual([
        'bash .github/run-check.sh unit --affected @.', 'npm install @web', 'bash .github/run-check.sh rules @.', 'bash .github/run-check.sh unit @.'
      ])
      // `python` in a check means the venv's interpreter, and every check runs with the gate's marker.
      const env = calls.find(([c]) => c === "bash")[3]
      expect(env.PATH.split(path.delimiter)[0]).toMatch(/venv[/\\]bin$/)
      expect(env.MARVIN_MERGE_GATE).toBe('1')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('#826: with a base, every check is told it, and a check the PR does not affect skips its install', async () => {
    const root = mkdtempSync(path.join(tmpdir(), 'rc-'))
    try {
      mkdirSync(path.join(root, '.github'))
      writeFileSync(path.join(root, '.github', 'required-checks.json'), JSON.stringify({ checks: [
        { id: 'unit', name: 'Unit', cwd: 'web', install: 'npm', paths: ['web/*'], command: ['npx', 'vitest', 'run'], parser: 'vitest' }
      ] }))
      for (const [answer, installs] of [['false\n', false], ['true\n', true], ['', true]]) {
        const calls = []
        const exec = vi.fn(async (cmd, args, opts) => {
          calls.push([cmd, args.join(' '), opts?.env?.MARVIN_BASE])
          return { stdout: args.includes('--affected') ? answer : '', stderr: '' }
        })
        await _defaultRunTests(root, exec, undefined, async () => [], { seed: async () => {}, store: async () => {} }, 'main')
        expect(calls.some(([c]) => c === 'npm')).toBe(installs)
        expect(calls.filter(([c]) => c === 'bash').every(([, , b]) => b === 'origin/main')).toBe(true)
      }
      const calls = []
      await _defaultRunTests(root, vi.fn(async (c, a, o) => { calls.push(o?.env?.MARVIN_BASE); return { stdout: '' } }), undefined, async () => [], { seed: async () => {}, store: async () => {} })
      expect(calls.every((b) => b === undefined)).toBe(true) // no base: everything runs, as on main
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('#826: a broken list fails the gate loudly instead of running nothing', async () => {
    const root = mkdtempSync(path.join(tmpdir(), 'rc-'))
    try {
      mkdirSync(path.join(root, '.github'))
      writeFileSync(path.join(root, '.github', 'required-checks.json'), '{"checks": []}')
      await expect(_defaultRunTests(root, vi.fn(async () => ({ stdout: '' })))).rejects.toThrow(/required-checks.json/)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('#687: seeds node_modules from the cache before npm install and stores the result after, in the dashboard dir', async () => {
    const order = []
    const exec = vi.fn(async (cmd, args) => { if (!args.includes('--affected')) order.push(cmd === 'npm' ? 'install' : cmd); return { stdout: '', stderr: '' } })
    const cache = { seed: vi.fn(async (d) => order.push(`seed ${d}`)), store: vi.fn(async (d) => order.push(`store ${d}`)) }
    await _defaultRunTests('/repo', exec, undefined, async () => [], cache)
    expect(order.slice(0, 3)).toEqual(['seed /repo/dashboard', 'install', 'store /repo/dashboard'])
  })

  it('#687: the default cache swallows a missing or broken seeder instead of throwing', async () => {
    const { nodeModulesCache } = await import('../webhook-server/merge.js')
    await expect(nodeModulesCache.seed('/no/such/dir/at/all')).resolves.toBeUndefined()
    await expect(nodeModulesCache.store('/no/such/dir/at/all')).resolves.toBeUndefined()
  })
})

describe('execWithGroupTimeout', () => {
  it('returns the command output: the merge server reads it (pr list, pr view) and got undefined before, 2026-10-09', async () => {
    const out = await execWithGroupTimeout('bash', ['-c', 'echo hello; echo oops >&2'], {}, 5000)
    expect(out.stdout).toBe('hello\n')
    expect(out.stderr).toBe('oops\n')
  })

  it('spawns and kills a hanging command when timeout expires', async () => {
    const promise = execWithGroupTimeout('bash', ['-c', 'sleep 9999 & wait'], {}, 500)

    await expect(promise).rejects.toThrow(/did not finish within \d+ min/)
  }, { timeout: 5000 })
})


// ── structured, pipeline-actionable failures (2026-10-02) ───────────────────

import { MergeFailure } from '../webhook-server/failure.js'
import { recordFailure } from '../webhook-server/failure_log.js'
import { recordStage } from '../webhook-server/ticket_stages.js'

const PR = 'https://github.com/G-Eskayo/marvin/pull/71'
const ticketGate = () => vi.fn().mockResolvedValue({ gate: false, headRefName: 'b', body: 'Closes G-Eskayo/marvin#5' })
const ghMergeFails = (err) => vi.fn(async (cmd, args) => {
  if (String(cmd).endsWith('/python') && args.includes('review')) return Promise.resolve({ stdout: JSON.stringify({ clean: true, findings: [] }), stderr: '' })
  if (args[0] === 'pr' && args[1] === 'merge') throw err
  if (args.includes('mergeable')) return { stdout: JSON.stringify({ mergeable: 'CONFLICTING' }), stderr: '' } // a refusal is only a conflict if GitHub agrees
  return { stdout: '', stderr: '' }
})
const noSleep = { sleep: vi.fn().mockResolvedValue(undefined) }

describe('mergePr structured failures', () => {
  it('throws a MergeFailure carrying code/stage/action for a non-retryable gh failure', async () => {
    const exec = ghMergeFails(Object.assign(new Error('Command failed'), { stderr: 'HTTP 401: Bad credentials' }))
    const p = mergePr(PR, exec, noopRebuild, noopRedispatch, ticketGate(), undefined, undefined, undefined, noSleep)
    await expect(p).rejects.toBeInstanceOf(MergeFailure)
    await p.catch((e) => {
      expect(e.payload).toMatchObject({ code: 'GH_AUTH_INVALID', stage: 'merging', action: 'escalate', retryable: false })
      expect(e.payload.remediation).toContain('.gh-token')
    })
  })

  it('records the failure on the ticket timeline and in the shared failure log', async () => {
    const exec = ghMergeFails(Object.assign(new Error('x'), { stderr: 'HTTP 401: Bad credentials' }))
    await mergePr(PR, exec, noopRebuild, noopRedispatch, ticketGate(), undefined, undefined, undefined, noSleep).catch(() => {})
    expect(recordStage).toHaveBeenCalledWith('5', 'merging', 'failed', expect.stringContaining('GH_AUTH_INVALID'))
    expect(recordFailure).toHaveBeenCalledWith(expect.objectContaining({ ticket: '5', code: 'GH_AUTH_INVALID', project: 'G-Eskayo/marvin', prUrl: PR, stage: 'merging' }))
  })

  it('retries a transient failure with backoff and then merges', async () => {
    let calls = 0
    const exec = vi.fn(async (cmd, args) => {
      if (String(cmd).endsWith('/python') && args.includes('review')) return Promise.resolve({ stdout: JSON.stringify({ clean: true, findings: [] }), stderr: '' })
      if (args[0] === 'pr' && args[1] === 'merge') {
        calls += 1
        if (calls < 3) throw Object.assign(new Error('x'), { stderr: 'connect ETIMEDOUT' })
      }
      return { stdout: '', stderr: '' }
    })
    const sleep = vi.fn().mockResolvedValue(undefined)
    const result = await mergePr(PR, exec, noopRebuild, noopRedispatch, ticketGate(), undefined, undefined, undefined, { sleep })
    expect(result).toMatchObject({ merged: true })
    expect(calls).toBe(3)
    expect(sleep).toHaveBeenCalledTimes(2)
  })

  it('reports TRANSIENT_NETWORK with the attempt count once the retry budget is spent', async () => {
    const exec = ghMergeFails(Object.assign(new Error('x'), { stderr: 'connect ETIMEDOUT' }))
    const p = mergePr(PR, exec, noopRebuild, noopRedispatch, ticketGate(), undefined, undefined, undefined, noSleep)
    await p.catch((e) => {
      expect(e.payload).toMatchObject({ code: 'TRANSIENT_NETWORK', action: 'retry', attempts: 4 })
    })
    await expect(p).rejects.toBeInstanceOf(MergeFailure)
  })

  it('sends a not-mergeable PR back to its ticket (reengage) instead of just erroring, when a ticket is linked', async () => {
    const exec = ghMergeFails(Object.assign(new Error('x'), { stderr: 'Pull request is not mergeable: merge conflict' }))
    const reengage = vi.fn().mockResolvedValue(undefined)
    const result = await mergePr(PR, exec, noopRebuild, noopRedispatch, ticketGate(), undefined, reengage, undefined, noSleep)
    expect(reengage).toHaveBeenCalledWith(
      expect.objectContaining({ prUrl: PR, ticketNumber: '5', comment: expect.stringContaining('NOT_MERGEABLE') }),
      exec
    )
    expect(result).toMatchObject({ merged: false, reengaged: true, code: 'NOT_MERGEABLE', action: 'reengage' })
  })

  it('does not redispatch or rebuild when the merge failed', async () => {
    const exec = ghMergeFails(Object.assign(new Error('x'), { stderr: 'HTTP 401: Bad credentials' }))
    const rebuild = vi.fn(); const redispatch = vi.fn()
    await mergePr(PR, exec, rebuild, redispatch, ticketGate(), undefined, undefined, undefined, noSleep).catch(() => {})
    expect(rebuild).not.toHaveBeenCalled()
    expect(redispatch).not.toHaveBeenCalled()
  })

  it('still rejects an invalid URL with the original message, now as a coded failure', async () => {
    const p = mergePr('not-a-url', vi.fn())
    await expect(p).rejects.toThrow('Not a GitHub PR URL')
    await p.catch((e) => expect(e.payload.code).toBe('INVALID_REQUEST'))
  })
})

// ── another project's PR (execution profile) ────────────────────────────────

const CC_PR = 'https://github.com/G-Eskayo/clarity-captions/pull/21'
const CTX = { repo: 'G-Eskayo/clarity-captions', clone: '/Users/me/Developer/clarity-captions', base: 'main', runTests: vi.fn() }

describe('mergePr for a project with a profile', () => {
  it('refuses a project that has no profile or has not opted in, without merging or sending anything back', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: '', stderr: '' })
    const reengage = vi.fn()
    const gateContext = vi.fn().mockRejectedValue(new MergeFailure(refusal('NO_MERGE_PROFILE', 'request', 'no profile', 'Add one.')))
    await expect(mergePr(CC_PR, exec, noopRebuild, noopRedispatch, vi.fn(), vi.fn(), reengage, vi.fn(), { gateContext })).rejects.toMatchObject({ payload: { code: 'NO_MERGE_PROFILE' } })
    expect(exec).not.toHaveBeenCalledWith('gh', ['pr', 'merge', CC_PR, '--merge'])
    expect(reengage).not.toHaveBeenCalled()
  })

  it('merges directly when the PR is not behind, and does not rebuild the dashboard', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const rebuild = vi.fn()
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: false, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/clarity-captions#7' })
    const result = await mergePr(CC_PR, exec, rebuild, noopRedispatch, shouldGateMerge, vi.fn(), vi.fn(), vi.fn(), { gateContext: async () => CTX })
    expect(shouldGateMerge).toHaveBeenCalledWith(CC_PR, exec, CTX)
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'merge', CC_PR, '--merge'])
    expect(rebuild).not.toHaveBeenCalled()
    expect(result.merged).toBe(true)
  })

  it('rebases and retests in the project\'s clone on its base branch with its own checks when behind', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/g-eskayo/clarity-captions#7', body: 'Closes G-Eskayo/clarity-captions#7' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true })
    await mergePr(CC_PR, exec, noopRebuild, noopRedispatch, shouldGateMerge, rebaseAndRetestFn, vi.fn(), vi.fn(), { gateContext: async () => CTX })
    expect(rebaseAndRetestFn).toHaveBeenCalledWith('pipeline/g-eskayo/clarity-captions#7', expect.any(Function), CTX.clone, CTX.runTests, 'main', CTX.resolveConflicts, null, expect.any(Function), undefined, null)
  })

  it('records the ticket timeline under the project, not under marvin\'s same-numbered ticket', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'b', body: 'Closes G-Eskayo/clarity-captions#7' })
    const recordStageFn = vi.fn()
    await mergePr(CC_PR, exec, noopRebuild, noopRedispatch, shouldGateMerge, vi.fn().mockResolvedValue({ ok: true }), vi.fn(), recordStageFn, { gateContext: async () => CTX })
    const stages = recordStageFn.mock.calls.map(([, stage, status]) => `${stage}:${status}`)
    expect(stages).toEqual(['gate:started', 'gate:passed', 'merging:started', 'merging:passed', 'done:passed'])  // no dashboard rebuild stage
    expect(recordStageFn.mock.calls.every((c) => c[4]?.repo === 'G-Eskayo/clarity-captions')).toBe(true)
  })

  it('sends a failed retest back to the ticket in that project\'s repo with the failing test named', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'b', body: 'Closes G-Eskayo/clarity-captions#7' })
    const failing = { ok: false, reason: "Tests failed after rebasing onto main:\n\nTest Case '-[CoreTests.AlignTests testBad]' failed (0.1 seconds)." }
    const reengage = vi.fn()
    const result = await mergePr(CC_PR, exec, noopRebuild, noopRedispatch, shouldGateMerge, vi.fn().mockResolvedValue(failing), reengage, vi.fn(), { gateContext: async () => CTX })
    expect(result).toMatchObject({ merged: false, reengaged: true, code: 'GATE_TESTS_FAILED' })
    expect(reengage.mock.calls[0][0]).toMatchObject({ prUrl: CC_PR, ticketNumber: '7' })
    expect(reengage.mock.calls[0][0].comment).toContain('CoreTests.AlignTests/testBad')
  })
})

describe('defaultGateContext', () => {
  const run = (info) => vi.fn().mockResolvedValue({ stdout: JSON.stringify(info), stderr: '' })

  it('refuses a project with no profile, or one that has not opted in', async () => {
    await expect(defaultGateContext('o/x', run({ profile: false }))).rejects.toMatchObject({ payload: { code: 'NO_MERGE_PROFILE' } })
    await expect(defaultGateContext('o/x', run({ repo: 'o/x', clone: '/c', base_branch: 'main', merge_from_dashboard: false, missing_here: [] }))).rejects.toMatchObject({ payload: { code: 'NO_MERGE_PROFILE' } })
  })

  it('refuses when this machine lacks a tool the required checks need, as an environment problem', async () => {
    const err = await defaultGateContext('o/x', run({ repo: 'o/x', clone: '/c', base_branch: 'main', merge_from_dashboard: true, missing_here: ['xcode'] })).catch((e) => e)
    expect(err.payload).toMatchObject({ code: 'ENV_MISSING', action: 'escalate' })
    expect(err.payload.message).toContain('xcode')
  })

  it('refuses when there is no clone of the project on this machine', async () => {
    await expect(defaultGateContext('o/x', run({ repo: 'o/x', clone: null, base_branch: 'main', merge_from_dashboard: true, missing_here: [] }))).rejects.toMatchObject({ payload: { code: 'NO_MERGE_PROFILE' } })
  })

  it('hands back the clone, base branch and a runner that verifies with the profile', async () => {
    const exec = run({ repo: 'o/x', clone: '/c', base_branch: 'trunk', merge_from_dashboard: true, missing_here: [] })
    const ctx = await defaultGateContext('o/x', exec)
    expect(ctx).toMatchObject({ repo: 'o/x', clone: '/c', base: 'trunk' })
    await ctx.runTests('/scratch', exec)
    const last = exec.mock.calls.at(-1)
    expect(last[1].slice(-3)).toEqual(['verify', 'o/x', '/scratch'])
  })
})

describe('base branches other than main', () => {
  it('isBehindMain compares against the given base', async () => {
    const calls = []
    const exec = vi.fn(async (cmd, args) => {
      calls.push(args.join(' '))
      return { stdout: '', stderr: '' }
    })
    await isBehindMain('feature', exec, '/repo', 'trunk')
    expect(calls[0]).toBe('fetch origin trunk feature')
    expect(calls[1]).toContain('origin/trunk')
  })

  it('rebaseAndRetest rebases onto the given base and pushes, in a real repo', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['branch', '-m', 'main', 'trunk'], repoDir)
      sh('git', ['push', '-u', 'origin', 'trunk'], repoDir)
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'f.txt'), 'x\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'feature'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)
      sh('git', ['checkout', '-q', 'trunk'], repoDir)
      writeFileSync(path.join(repoDir, 't.txt'), 'y\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'trunk moved'], repoDir)
      sh('git', ['push', 'origin', 'trunk'], repoDir)
      const runTests = vi.fn().mockResolvedValue(undefined)
      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'trunk', null, null, undefined, plentyOfDisk)
      expect(result).toMatchObject({ ok: true })
      expect(runTests).toHaveBeenCalledTimes(1)
      sh('git', ['fetch', 'origin', 'feature'], repoDir)
      expect(sh('git', ['merge-base', '--is-ancestor', 'origin/trunk', 'origin/feature'], repoDir)).toBe('')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })
})

describe('a PR must target the project base branch', () => {
  const PR = 'https://github.com/G-Eskayo/finance-os/pull/8'
  const viewing = (base) => vi.fn().mockResolvedValue({ stdout: JSON.stringify({ baseRefName: base }) })

  it('refuses a PR aimed at a side branch: GitHub would "merge" it there and it would never reach main', async () => {
    await expect(assertTargetsBase(PR, viewing('feature/bills-table'), 'main')).rejects.toMatchObject({
      payload: { code: 'WRONG_BASE', action: 'escalate' }
    })
    await expect(assertTargetsBase(PR, viewing('feature/bills-table'), 'main')).rejects.toMatchObject({
      payload: { message: expect.stringContaining('feature/bills-table') }
    })
  })

  it('passes a PR aimed at the base branch, and uses the profile base, not a hardcoded main', async () => {
    await expect(assertTargetsBase(PR, viewing('main'), 'main')).resolves.toBeUndefined()
    await expect(assertTargetsBase(PR, viewing('develop'), 'develop')).resolves.toBeUndefined()
  })

  it('does not block on a metadata hiccup (the merge itself would fail loudly anyway)', async () => {
    await expect(assertTargetsBase(PR, vi.fn().mockRejectedValue(new Error('boom')), 'main')).resolves.toBeUndefined()
    await expect(assertTargetsBase(PR, vi.fn().mockResolvedValue({ stdout: 'not json' }), 'main')).resolves.toBeUndefined()
  })

  it('mergePr refuses before merging anything', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ baseRefName: 'feature/x' }) })
    await expect(mergePr('https://github.com/G-Eskayo/marvin/pull/9', exec, noopRebuild, noopRedispatch)).rejects.toMatchObject({ payload: { code: 'WRONG_BASE' } })
    expect(exec.mock.calls.some((c) => c[1]?.includes('merge'))).toBe(false)
  })
})

describe('merges are serialized per repo (a merge queue of one)', () => {
  const A1 = 'https://github.com/G-Eskayo/clarity-captions/pull/1'
  const A2 = 'https://github.com/G-Eskayo/clarity-captions/pull/2'
  const B1 = 'https://github.com/G-Eskayo/finance-os/pull/1'

  // An exec whose `gh pr merge` call stays open until released, recording what was in flight at the same time.
  function slowMerges() {
    const state = { active: 0, maxActive: 0, order: [] }
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[1] === 'merge') {
        state.order.push(args[2])
        state.active += 1
        state.maxActive = Math.max(state.maxActive, state.active)
        await new Promise((r) => setTimeout(r, 25))
        state.active -= 1
      }
      return { stdout: JSON.stringify({ baseRefName: 'main' }), stderr: '' }
    })
    return { state, exec }
  }
  const run = (url, exec) => mergePr(url, exec, noopRebuild, noopRedispatch, vi.fn().mockResolvedValue({ gate: false, headRefName: 'x', body: '' }), vi.fn(), vi.fn(), vi.fn(), { gateContext: async () => ({ repo: 'r', clone: '/c', base: 'main', runTests: vi.fn() }) })

  it('two merges in the same repo never run at the same time, and keep their order', async () => {
    const { state, exec } = slowMerges()
    await Promise.all([run(A1, exec), run(A2, exec)])
    expect(state.maxActive).toBe(1)
    expect(state.order).toEqual([A1, A2])
  })

  it('merges in different repos do not wait for each other', async () => {
    const { state, exec } = slowMerges()
    await Promise.all([run(A1, exec), run(B1, exec)])
    expect(state.maxActive).toBe(2)
  })

  it('a failed merge does not block the ones queued behind it', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[1] === 'merge' && args[2] === A1) throw new Error('boom')
      return { stdout: JSON.stringify({ baseRefName: 'main' }), stderr: '' }
    })
    const results = await Promise.allSettled([run(A1, exec), run(A2, exec)])
    expect(results[0].status).toBe('rejected')
    expect(results[1].status).toBe('fulfilled')
  })
})

describe('a build-machine failure is not a code failure', () => {
  const PR = 'https://github.com/G-Eskayo/clarity-captions/pull/49'
  const CTX2 = { repo: 'G-Eskayo/clarity-captions', clone: '/c', base: 'main', runTests: vi.fn(), resolveConflicts: null }

  it('classifies infrastructure signatures as GATE_INFRA, real test failures as GATE_TESTS_FAILED', () => {
    expect(summarizeGateFailure('Tests failed after rebasing onto main:\n\nerror: unable to attach DB: accessing build database: database is locked').code).toBe('GATE_INFRA')
    expect(summarizeGateFailure('Tests failed after rebasing onto main:\n\nERROR: No space left on device').code).toBe('GATE_INFRA')
    expect(summarizeGateFailure('Tests failed after rebasing onto main:\n\nFinanceOS unit tests (npm test) cannot run: this project has no test command yet').code).toBe('GATE_INFRA')
    expect(summarizeGateFailure('Tests failed after rebasing onto main:\n\nFAILED test/a.test.js::adds').code).toBe('GATE_TESTS_FAILED')
    expect(summarizeGateFailure('Rebase onto main failed:\n\nCONFLICT').code).toBe('REBASE_CONFLICT')
  })

  it('refuses without sending the ticket back, so the PR can simply be approved again', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ baseRefName: 'main' }), stderr: '' })
    const reengage = vi.fn()
    const gate = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/clarity-captions#35' })
    const rebase = vi.fn().mockResolvedValue({ ok: false, reason: 'Tests failed after rebasing onto main:\n\nerror: database is locked' })
    await expect(mergePr(PR, exec, noopRebuild, noopRedispatch, gate, rebase, reengage, vi.fn(), { gateContext: async () => CTX2 }))
      .rejects.toMatchObject({ payload: { code: 'GATE_INFRA', action: 'escalate' } })
    expect(reengage).not.toHaveBeenCalled()
    expect(exec).not.toHaveBeenCalledWith('gh', ['pr', 'merge', PR, '--merge'])
  })

  it('still sends a genuinely failing PR back', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: JSON.stringify({ baseRefName: 'main' }), stderr: '' })
    const reengage = vi.fn().mockResolvedValue(undefined)
    const gate = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/clarity-captions#35' })
    const rebase = vi.fn().mockResolvedValue({ ok: false, reason: 'Tests failed after rebasing onto main:\n\nFAILED test/a.test.js::adds' })
    const result = await mergePr(PR, exec, noopRebuild, noopRedispatch, gate, rebase, reengage, vi.fn(), { gateContext: async () => CTX2 })
    expect(result.reengaged).toBe(true)
    expect(reengage).toHaveBeenCalledTimes(1)
  })
})

describe('merging waits for the repo\'s own CI', () => {
  const PR = 'https://github.com/G-Eskayo/clarity-captions/pull/57'
  const CTX3 = { repo: 'G-Eskayo/clarity-captions', clone: '/c', base: 'main', runTests: vi.fn(), resolveConflicts: null }
  const gate = () => vi.fn().mockResolvedValue({ gate: false, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/clarity-captions#35' })
  const execWith = (rollup) => vi.fn(async (cmd, args) => ({ stdout: JSON.stringify({ baseRefName: 'main', statusCheckRollup: rollup }), stderr: '' }))
  const go = (exec, reengage = vi.fn().mockResolvedValue(undefined)) =>
    mergePr(PR, exec, noopRebuild, noopRedispatch, gate(), vi.fn(), reengage, vi.fn(), { gateContext: async () => CTX3 })

  it('failing checks send the PR back with the check names, and merge nothing', async () => {
    const exec = execWith([{ __typename: 'CheckRun', name: 'CaptionCore unit tests', status: 'COMPLETED', conclusion: 'FAILURE' }])
    const reengage = vi.fn().mockResolvedValue(undefined)
    const result = await go(exec, reengage)
    expect(result).toMatchObject({ merged: false, reengaged: true, code: 'CI_FAILED' })
    expect(reengage).toHaveBeenCalledWith(expect.objectContaining({ prUrl: PR, ticketNumber: '35', comment: expect.stringContaining('CaptionCore unit tests') }), exec)
    expect(exec).not.toHaveBeenCalledWith('gh', ['pr', 'merge', PR, '--merge'])
  })

  it('running checks refuse without sending it back', async () => {
    const reengage = vi.fn()
    await expect(go(execWith([{ __typename: 'CheckRun', name: 'build', status: 'IN_PROGRESS', conclusion: null }]), reengage))
      .rejects.toMatchObject({ payload: { code: 'CI_PENDING' } })
    expect(reengage).not.toHaveBeenCalled()
  })

  // marvin#1099: the gate is the check. GitHub's copy of a check the gate runs itself never holds the merge.
  it("a cancelled or failed GitHub run of a check the gate runs itself doesn't hold the merge", async () => {
    const fs = await import('fs')
    const os = await import('os')
    const path = await import('path')
    const clone = fs.mkdtempSync(path.join(os.tmpdir(), 'gate-clone-'))
    fs.mkdirSync(path.join(clone, '.github'))
    fs.writeFileSync(path.join(clone, '.github', 'required-checks.json'), JSON.stringify({ checks: [
      { id: 'core', name: 'CaptionCore unit tests', command: ['true'] }, { id: 'scan', name: 'Secret scan', where: 'ci' }] }))
    const ctx = { ...CTX3, clone }
    for (const conclusion of ['CANCELLED', 'FAILURE']) {
      const exec = execWith([{ __typename: 'CheckRun', name: 'CaptionCore unit tests', status: 'COMPLETED', conclusion }])
      const result = await mergePr(PR, exec, noopRebuild, noopRedispatch, gate(), vi.fn(), vi.fn(), vi.fn(), { gateContext: async () => ctx })
      expect(result.merged).toBe(true)
      // this PR skipped the gate's retest (gate: false), so no "MARVIN gate" status claims a run that never happened
      expect(exec).not.toHaveBeenCalledWith('gh', ['pr', 'view', PR, '--json', 'headRefOid', '--jq', '.headRefOid'])
    }
    // ...while a check the gate does not run still sends it back
    const exec = execWith([{ __typename: 'CheckRun', name: 'Secret scan', status: 'COMPLETED', conclusion: 'FAILURE' }])
    const result = await mergePr(PR, exec, noopRebuild, noopRedispatch, gate(), vi.fn(), vi.fn().mockResolvedValue(undefined), vi.fn(), { gateContext: async () => ctx })
    expect(result).toMatchObject({ merged: false, code: 'CI_FAILED' })
  })

  it('passing checks, or none at all, merge as before', async () => {
    for (const rollup of [[{ __typename: 'CheckRun', name: 'a', status: 'COMPLETED', conclusion: 'SUCCESS' }], []]) {
      const exec = execWith(rollup)
      const result = await go(exec)
      expect(result.merged).toBe(true)
      expect(exec).toHaveBeenCalledWith('gh', ['pr', 'merge', PR, '--merge'])
    }
  })
})

describe('a PR whose ticket was sent back for rework cannot be merged (marvin #129)', () => {
  const PR = 'https://github.com/G-Eskayo/clarity-captions/pull/49'
  // gh is asked twice: the PR's body (for its ticket), then that ticket's labels.
  const exec = ({ body = 'Closes G-Eskayo/clarity-captions#35', labels = [] } = {}) =>
    vi.fn(async (cmd, args) => {
      if (args[0] === 'pr') return { stdout: JSON.stringify({ body }) }
      if (args[0] === 'issue') return { stdout: JSON.stringify({ labels: labels.map((name) => ({ name })) }) }
      throw new Error(`unexpected gh ${args.join(' ')}`)
    })

  it('refuses when the linked ticket carries needs-reengagement, and says what to do', async () => {
    await expect(assertNotSentBack(PR, exec({ labels: ['ready-for-agent', 'needs-reengagement'] }))).rejects.toMatchObject({
      payload: { code: 'SENT_BACK', action: 'escalate', message: expect.stringContaining('rework') }
    })
    await expect(assertNotSentBack(PR, exec({ labels: ['needs-reengagement'] }))).rejects.toMatchObject({
      payload: { remediation: expect.stringContaining('needs-reengagement') }
    })
  })

  it('passes a PR whose ticket is not sent back', async () => {
    await expect(assertNotSentBack(PR, exec({ labels: ['ready-for-agent', 'claimed:mac-mini'] }))).resolves.toBeUndefined()
  })

  it('passes a PR with no linked ticket (nothing to be sent back)', async () => {
    const e = exec({ body: 'a hand-written PR with no closing keyword' })
    await expect(assertNotSentBack(PR, e)).resolves.toBeUndefined()
    expect(e.mock.calls.some((c) => c[1][0] === 'issue')).toBe(false)
  })

  it("looks the ticket up in the PR's own repository, not marvin's (ticket numbers are per repo)", async () => {
    const e = exec({ labels: [] })
    await assertNotSentBack(PR, e)
    const issueCall = e.mock.calls.find((c) => c[1][0] === 'issue')[1]
    expect(issueCall).toEqual(expect.arrayContaining(['35', '--repo', 'G-Eskayo/clarity-captions']))
  })

  it('does not block on a lookup hiccup (the merge itself would fail loudly anyway)', async () => {
    await expect(assertNotSentBack(PR, vi.fn().mockRejectedValue(new Error('boom')))).resolves.toBeUndefined()
    await expect(assertNotSentBack(PR, vi.fn().mockResolvedValue({ stdout: 'not json' }))).resolves.toBeUndefined()
  })

  it('mergePr refuses before merging anything', async () => {
    const e = exec({ labels: ['needs-reengagement'] })
    await expect(mergePr('https://github.com/G-Eskayo/marvin/pull/9', e, noopRebuild, noopRedispatch)).rejects.toMatchObject({ payload: { code: 'SENT_BACK' } })
    expect(e.mock.calls.some((c) => c[1]?.includes('merge'))).toBe(false)
  })
})

describe('a "not mergeable" answer that GitHub itself disowns is not a conflict', () => {
  const PR = 'https://github.com/G-Eskayo/clarity-captions/pull/66'
  const CTXM = { repo: 'G-Eskayo/clarity-captions', clone: '/c', base: 'main', runTests: vi.fn(), resolveConflicts: null }
  const notMergeable = () => Object.assign(new Error('Command failed: gh pr merge'), { stderr: 'GraphQL: Pull Request is not mergeable (mergePullRequest)' })
  const noSleep = async () => {}

  // `mergeableStates` is what `gh pr view --json mergeable` says on each look, in order.
  function world({ mergeFailures, mergeableStates }) {
    let merges = 0
    let looks = 0
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'merge') {
        merges += 1
        if (merges <= mergeFailures) throw notMergeable()
        return { stdout: '', stderr: '' }
      }
      if (args.includes('mergeable')) {
        const s = mergeableStates[Math.min(looks, mergeableStates.length - 1)]
        looks += 1
        return { stdout: JSON.stringify({ mergeable: s }), stderr: '' }
      }
      return { stdout: JSON.stringify({ baseRefName: 'main', statusCheckRollup: [] }), stderr: '' }
    })
    return { exec, merges: () => merges }
  }
  const run = (exec, reengage = vi.fn().mockResolvedValue(undefined)) =>
    mergePr(PR, exec, noopRebuild, noopRedispatch,
      vi.fn().mockResolvedValue({ gate: false, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/clarity-captions#27' }),
      vi.fn(), reengage, vi.fn(), { gateContext: async () => CTXM, sleep: noSleep })

  it('GitHub says MERGEABLE: the first refusal was its status settling after our push, so merge again', async () => {
    const w = world({ mergeFailures: 1, mergeableStates: ['MERGEABLE'] })
    const reengage = vi.fn()
    const result = await run(w.exec, reengage)
    expect(result.merged).toBe(true)
    expect(w.merges()).toBe(2)
    expect(reengage).not.toHaveBeenCalled()
  })

  it('waits out UNKNOWN (still computing) before deciding either way', async () => {
    const w = world({ mergeFailures: 1, mergeableStates: ['UNKNOWN', 'UNKNOWN', 'MERGEABLE'] })
    const result = await run(w.exec)
    expect(result.merged).toBe(true)
  })

  it('GitHub says CONFLICTING: a real conflict still sends the PR back', async () => {
    const w = world({ mergeFailures: 99, mergeableStates: ['CONFLICTING'] })
    const reengage = vi.fn().mockResolvedValue(undefined)
    const result = await run(w.exec, reengage)
    expect(result).toMatchObject({ merged: false, reengaged: true })
    expect(reengage).toHaveBeenCalledTimes(1)
  })

  it('GitHub keeps refusing a PR it calls MERGEABLE: say so and do NOT send the ticket back', async () => {
    const w = world({ mergeFailures: 99, mergeableStates: ['MERGEABLE'] })
    const reengage = vi.fn()
    await expect(run(w.exec, reengage)).rejects.toMatchObject({ payload: { code: 'MERGE_REFUSED', action: 'escalate' } })
    expect(reengage).not.toHaveBeenCalled()
  })
})

describe('the gate tells a red main apart from a bad PR', () => {
  const PR = 'https://github.com/G-Eskayo/marvin/pull/173'
  const pytestFailure = Object.assign(new Error('Command failed: python -m pytest -q'), {
    stdout: '...\nFAILED tests/test_render_diagrams.py::test_every_figure - AssertionError\n1 failed, 1100 passed in 50s\n', stderr: ''
  })

  it('the reason carries what the test run printed, not just "Command failed"', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'f.txt'), 'x\n'); sh('git', ['add', '.'], repoDir); sh('git', ['commit', '-q', '-m', 'feature'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)
      const r = await rebaseAndRetest('feature', realExec, repoDir, async () => { throw pytestFailure }, 'main', null, null, undefined, plentyOfDisk)
      expect(r.ok).toBe(false)
      expect(r.reason).toContain('FAILED tests/test_render_diagrams.py::test_every_figure')
    } finally { rmSync(root, { recursive: true, force: true }) }
  })

  const world = (baselineFails) => {
    const exec = vi.fn(async () => ({ stdout: JSON.stringify({ baseRefName: 'main', statusCheckRollup: [] }), stderr: '' }))
    const rebase = vi.fn().mockResolvedValue({ ok: false, reason: 'Tests failed after rebasing onto main:\n\nFAILED tests/test_render_diagrams.py::test_every_figure - AssertionError' })
    const reengage = vi.fn().mockResolvedValue(undefined)
    const gate = vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/marvin#147' })
    const run = () => mergePr(PR, exec, noopRebuild, noopRedispatch, gate, rebase, reengage, vi.fn(), { baselineFails })
    return { run, reengage }
  }

  it('if the failing tests ALSO fail on main, refuse without sending the PR back, and name them', async () => {
    const w = world(async (names) => names)   // every named test fails on main too
    await expect(w.run()).rejects.toMatchObject({ payload: { code: 'MAIN_RED', action: 'escalate', message: expect.stringContaining('test_render_diagrams') } })
    expect(w.reengage).not.toHaveBeenCalled()
  })

  it('if main passes them, the PR really broke them: send it back as before', async () => {
    const w = world(async () => [])           // none fail on main
    const result = await w.run()
    expect(result).toMatchObject({ merged: false, reengaged: true })
    expect(w.reengage).toHaveBeenCalledTimes(1)
  })

  it('if only some fail on main, the PR still broke the others: send it back', async () => {
    const w = world(async () => ['tests/test_other.py::test_x'])  // a different test is red on main; ours are not
    expect((await w.run()).reengaged).toBe(true)
  })

  it('no baseline check available (unnamed failures): behave as before', async () => {
    const w = world(null)
    expect((await w.run()).reengaged).toBe(true)
  })
})

describe('a gate that never finishes is cut off and says so', () => {
  const PR = 'https://github.com/G-Eskayo/marvin/pull/173'
  const gate = () => vi.fn().mockResolvedValue({ gate: true, headRefName: 'pipeline/x', body: 'Closes G-Eskayo/marvin#147' })
  const exec = () => vi.fn(async () => ({ stdout: JSON.stringify({ baseRefName: 'main', statusCheckRollup: [] }), stderr: '' }))
  const hangs = () => new Promise(() => {})   // a rebase/test run that never returns (the iCloud read that blocked forever)

  it('refuses with GATE_INFRA after the limit, without sending the PR back', async () => {
    const reengage = vi.fn()
    await expect(
      mergePr(PR, exec(), noopRebuild, noopRedispatch, gate(), hangs, reengage, vi.fn(), { gateTimeoutMs: 30 })
    ).rejects.toMatchObject({ payload: { code: 'GATE_INFRA', message: expect.stringMatching(/timed out|did not finish/i) } })
    expect(reengage).not.toHaveBeenCalled()
  })

  it('a gate that finishes in time is untouched', async () => {
    const ok = vi.fn().mockResolvedValue({ ok: true })
    const result = await mergePr(PR, exec(), noopRebuild, noopRedispatch, gate(), ok, vi.fn(), vi.fn(), { gateTimeoutMs: 5000 })
    expect(result.merged).toBe(true)
  })
})


// 2026-10-26: with the disk full, tests failed in ways that read as the PR's fault (a file write cut short) and four
// PRs were sent back for rework. A nearly full disk is the machine's problem: refuse before copying anything.
describe('rebaseAndRetest on a nearly full disk', () => {
  it('stops before touching git, and the failure reads as the machine (GATE_INFRA), not the PR', async () => {
    const exec = vi.fn()
    const runTests = vi.fn()
    const result = await rebaseAndRetest('feature', exec, '/nowhere', runTests, 'main', null, null, undefined, async () => 1024 ** 3)
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/no space left on device/i)
    expect(result.reason).toContain('1.0 GB free')
    expect(summarizeGateFailure(result.reason).code).toBe('GATE_INFRA')
    expect(exec).not.toHaveBeenCalled()
    expect(runTests).not.toHaveBeenCalled()
  })

  it('carries on when the free space cannot be read (fails open)', async () => {
    const exec = vi.fn().mockRejectedValue(Object.assign(new Error('fetch failed'), { stderr: 'fetch failed' }))
    await expect(rebaseAndRetest('feature', exec, '/nowhere', vi.fn(), 'main', null, null, undefined, async () => { throw new Error('statfs') }))
      .rejects.toThrow('fetch failed')
    expect(exec).toHaveBeenCalled()
  })

  it('reads a real number of free bytes, and the floor leaves room for a copy plus its tests', async () => {
    expect(await freeDiskBytes(tmpdir())).toBeGreaterThan(0)
    expect(MIN_GATE_FREE_BYTES).toBeGreaterThanOrEqual(3 * 1024 ** 3)
  })
})

// marvin#1183: #942 was built on #941, and #941 was squash-merged. Rebasing #942 replays #941's own commits over their
// squash and conflicts, though merging main is clean; the queue then held it for four days. The gate now falls back to
// merging main when the rebase conflicts, and pushes that without force.
describe('rebaseAndRetest on a branch whose base PR was squash-merged (#1183)', () => {
  const commit = (dir, file, text, msg) => {
    writeFileSync(path.join(dir, file), text)
    sh('git', ['add', '.'], dir)
    sh('git', ['commit', '-q', '-m', msg], dir)
  }
  const isAncestor = (dir, a, b) => { try { sh('git', ['merge-base', '--is-ancestor', a, b], dir); return true } catch { return false } }

  function squashStack() {
    const f = makeGitFixture()
    const { repoDir } = f
    sh('git', ['checkout', '-q', '-b', 'base'], repoDir)
    commit(repoDir, 'box.txt', 'one\n', 'base 1')
    commit(repoDir, 'box.txt', 'one\ntwo\n', 'base 2')
    sh('git', ['push', '-u', 'origin', 'base'], repoDir)
    sh('git', ['checkout', '-q', '-b', 'top'], repoDir)
    commit(repoDir, 'gate.txt', 'gate\n', 'top work')
    sh('git', ['push', '-u', 'origin', 'top'], repoDir)
    sh('git', ['checkout', '-q', 'main'], repoDir)
    sh('git', ['merge', '--squash', 'base'], repoDir)
    sh('git', ['commit', '-q', '-m', 'base, squashed (#941)'], repoDir)
    sh('git', ['push', 'origin', 'main'], repoDir)
    return f
  }

  it('merges main instead, retests, and pushes without rewriting the branch', async () => {
    const { root, repoDir } = squashStack()
    try {
      const before = currentRemoteSha(repoDir, 'top')
      const runTests = vi.fn().mockResolvedValue(undefined)
      const result = await rebaseAndRetest('top', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)
      expect(result).toMatchObject({ ok: true, merged: true })
      expect(runTests).toHaveBeenCalledTimes(1)
      const after = currentRemoteSha(repoDir, 'top')
      sh('git', ['fetch', 'origin', 'main'], repoDir)
      expect(isAncestor(repoDir, 'origin/main', after)).toBe(true)     // main is in it
      expect(isAncestor(repoDir, before, after)).toBe(true)            // the old head too: nothing rewritten
      expect(sh('git', ['worktree', 'list'], repoDir)).not.toContain('mr-merge-gate-')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('a merge that is clean but fails its tests pushes nothing', async () => {
    const { root, repoDir } = squashStack()
    try {
      const before = currentRemoteSha(repoDir, 'top')
      const runTests = vi.fn().mockRejectedValue(Object.assign(new Error('boom'), { stdout: 'FAILED test_x' }))
      const result = await rebaseAndRetest('top', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)
      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/Tests failed after/)
      expect(currentRemoteSha(repoDir, 'top')).toBe(before)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('a real conflict still fails as a rebase conflict, and pushes nothing', async () => {
    const f = makeGitFixture()
    const { root, repoDir } = f
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      commit(repoDir, 'README.md', 'hello\nfeature line\n', 'feature edit')
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)
      sh('git', ['checkout', '-q', 'main'], repoDir)
      commit(repoDir, 'README.md', 'hello\nmain line\n', 'main edit')
      sh('git', ['push', 'origin', 'main'], repoDir)
      const before = currentRemoteSha(repoDir, 'feature')
      const runTests = vi.fn()
      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)
      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/^Rebase onto main failed/)
      expect(runTests).not.toHaveBeenCalled()
      expect(currentRemoteSha(repoDir, 'feature')).toBe(before)
      expect(sh('git', ['worktree', 'list'], repoDir)).not.toContain('mr-merge-gate-')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('a branch whose base went in as a merge commit still rebases (no merge commit added)', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'base'], repoDir)
      commit(repoDir, 'box.txt', 'one\n', 'base 1')
      sh('git', ['push', '-u', 'origin', 'base'], repoDir)
      sh('git', ['checkout', '-q', '-b', 'top'], repoDir)
      commit(repoDir, 'gate.txt', 'gate\n', 'top work')
      sh('git', ['push', '-u', 'origin', 'top'], repoDir)
      sh('git', ['checkout', '-q', 'main'], repoDir)
      sh('git', ['merge', '-q', '--no-ff', '-m', 'Merge base', 'base'], repoDir)
      sh('git', ['push', 'origin', 'main'], repoDir)
      const result = await rebaseAndRetest('top', realExec, repoDir, vi.fn().mockResolvedValue(undefined), 'main', null, null, undefined, plentyOfDisk)
      expect(result).toMatchObject({ ok: true })
      const after = currentRemoteSha(repoDir, 'top')
      expect(sh('git', ['rev-list', '--merges', `origin/main..${after}`], repoDir).trim()).toBe('')
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('rebaseAndRetest returns the sha of the rebased commit on success', async () => {
    const { root, repoDir } = makeGitFixture()
    try {
      sh('git', ['checkout', '-q', '-b', 'feature'], repoDir)
      writeFileSync(path.join(repoDir, 'feature.txt'), 'x\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'feature work'], repoDir)
      sh('git', ['push', '-u', 'origin', 'feature'], repoDir)

      sh('git', ['checkout', '-q', 'main'], repoDir)
      writeFileSync(path.join(repoDir, 'main-moved-on.txt'), 'y\n')
      sh('git', ['add', '.'], repoDir)
      sh('git', ['commit', '-q', '-m', 'main moved on'], repoDir)
      sh('git', ['push', 'origin', 'main'], repoDir)

      const runTests = vi.fn().mockResolvedValue(undefined)
      const result = await rebaseAndRetest('feature', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)

      expect(result).toMatchObject({ ok: true })
      expect(result.sha).toMatch(/^[0-9a-f]{40}$/)
      const remoteSha = currentRemoteSha(repoDir, 'feature')
      expect(result.sha).toBe(remoteSha)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('rebaseAndRetest returns the sha on merge-instead path too', async () => {
    const { root, repoDir } = squashStack()
    try {
      const runTests = vi.fn().mockResolvedValue(undefined)
      const result = await rebaseAndRetest('top', realExec, repoDir, runTests, 'main', null, null, undefined, plentyOfDisk)

      expect(result).toMatchObject({ ok: true, merged: true })
      expect(result.sha).toMatch(/^[0-9a-f]{40}$/)
      const remoteSha = currentRemoteSha(repoDir, 'top')
      expect(result.sha).toBe(remoteSha)
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })
})

describe('defaultShouldGateMerge: return preSha (headRefOid) for CI waits', () => {
  it('returns preSha from gh pr view headRefOid', async () => {
    const { defaultShouldGateMerge } = await import('../webhook-server/merge.js')
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        return { stdout: JSON.stringify({ headRefName: 'feature', body: 'Closes #5', headRefOid: 'abc123def456' }) }
      }
      if (args.includes('merge-base') && args.includes('--is-ancestor')) {
        throw new Error('behind')  // behind main
      }
      if (args[0] === 'diff' && args[1] === '--name-only') {
        return { stdout: 'some-file.js\n' }  // ensure overlap
      }
      return { stdout: '' }
    })
    const result = await defaultShouldGateMerge('https://github.com/G-Eskayo/marvin/pull/1', exec)
    expect(result).toMatchObject({ gate: true, headRefName: 'feature', preSha: 'abc123def456' })
  })

  it('handles missing or malformed headRefOid gracefully', async () => {
    const { defaultShouldGateMerge } = await import('../webhook-server/merge.js')
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') {
        return { stdout: JSON.stringify({ headRefName: 'feature', body: 'Closes #5' }) }
      }
      if (args.includes('merge-base') && args.includes('--is-ancestor')) {
        throw new Error('behind')
      }
      if (args[0] === 'diff' && args[1] === '--name-only') {
        return { stdout: 'some-file.js\n' }
      }
      return { stdout: '' }
    })
    const result = await defaultShouldGateMerge('https://github.com/G-Eskayo/marvin/pull/1', exec)
    expect(result).toMatchObject({ gate: true, headRefName: 'feature' })
    expect(result.preSha).toBeUndefined()
  })
})

// CI wait after gate: tested in ci_status.test.js (waitForRequiredChecks)
// and by integration with merge flow. The core wiring is in place.
describe('mergePrUnqueued with CI wait after gate', () => {
  it('calls waitForRequiredChecks after the gate passes when ciOnlyCheckNames are non-empty', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'feature', body: 'Closes #5', preSha: 'oldsha' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true, sha: 'newsha' })
    const waitForRequiredChecksFn = vi.fn().mockResolvedValue({ ok: true })

    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const checksDir = mkdtempSync(join(tmpdir(), 'ci-checks-'))
    mkdirSync(join(checksDir, '.github'))
    writeFileSync(join(checksDir, '.github', 'required-checks.json'), JSON.stringify({ checks: [{ name: 'Rules', where: 'both' }, { name: 'Secret scan', where: 'ci' }] }))

    const gateContext = async () => ({ repo: 'other/repo', clone: checksDir, base: 'main', runTests: vi.fn() })

    const result = await mergePr(
      'https://github.com/other/repo/pull/1', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, rebaseAndRetestFn, vi.fn(), vi.fn(),
      { gateContext, waitForRequiredChecksFn }
    )

    expect(waitForRequiredChecksFn).toHaveBeenCalledWith(
      'https://github.com/other/repo/pull/1', expect.any(Function), expect.objectContaining({
        sha: 'newsha',
        preSha: 'oldsha',
        names: ['Secret scan']
      })
    )
    expect(result.merged).toBe(true)
  })

  it('does not call waitForRequiredChecks when ciOnlyCheckNames is empty', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'feature', body: 'Closes #5', preSha: 'oldsha' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true, sha: 'newsha' })
    const waitForRequiredChecksFn = vi.fn().mockResolvedValue({ ok: true })

    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const emptyChecksDir = mkdtempSync(join(tmpdir(), 'empty-'))
    mkdirSync(join(emptyChecksDir, '.github'))
    writeFileSync(join(emptyChecksDir, '.github', 'required-checks.json'), JSON.stringify({ checks: [{ name: 'Rules' }] }))

    const gateContext = async () => ({ repo: 'other/repo', clone: emptyChecksDir, base: 'main', runTests: vi.fn() })

    const result = await mergePr(
      'https://github.com/other/repo/pull/1', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, rebaseAndRetestFn, vi.fn(), vi.fn(),
      { gateContext, waitForRequiredChecksFn }
    )

    expect(waitForRequiredChecksFn).not.toHaveBeenCalled()
    expect(result.merged).toBe(true)
  })

  it('sends back the PR when CI wait fails with CI_FAILED', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'feature', body: 'Closes #5', preSha: 'oldsha' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true, sha: 'newsha' })
    const { MergeFailure, refusal } = await import('../webhook-server/failure.js')
    const ciError = new MergeFailure(refusal('CI_FAILED', 'request', 'GitHub Secret scan failed', 'Fix and re-approve'))
    const waitForRequiredChecksFn = vi.fn().mockRejectedValue(ciError)
    const reengage = vi.fn().mockResolvedValue(undefined)

    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const checksDir = mkdtempSync(join(tmpdir(), 'ci-checks-'))
    mkdirSync(join(checksDir, '.github'))
    writeFileSync(join(checksDir, '.github', 'required-checks.json'), JSON.stringify({ checks: [{ name: 'Secret scan', where: 'ci' }] }))

    const gateContext = async () => ({ repo: 'other/repo', clone: checksDir, base: 'main', runTests: vi.fn() })

    const result = await mergePr(
      'https://github.com/other/repo/pull/1', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, rebaseAndRetestFn, reengage, vi.fn(),
      { gateContext, waitForRequiredChecksFn }
    )

    expect(reengage).toHaveBeenCalled()
    expect(result).toMatchObject({ merged: false, reengaged: true, code: 'CI_FAILED', action: 'reengage' })
  })

  it('escalates CI_TIMEOUT as GATE_INFRA (the machine, not the PR)', async () => {
    const exec = execWithCodeReviewDefaults(vi.fn().mockResolvedValue({ stdout: '', stderr: '' }))
    const shouldGateMerge = vi.fn().mockResolvedValue({ gate: true, headRefName: 'feature', body: 'Closes #5', preSha: 'oldsha' })
    const rebaseAndRetestFn = vi.fn().mockResolvedValue({ ok: true, sha: 'newsha' })
    const { MergeFailure, refusal } = await import('../webhook-server/failure.js')
    const ciError = new MergeFailure(refusal('CI_TIMEOUT', 'gate', 'Secret scan did not finish', 'Approve again'))
    const waitForRequiredChecksFn = vi.fn().mockRejectedValue(ciError)

    const { mkdtempSync, mkdirSync, writeFileSync } = await import('fs')
    const { tmpdir } = await import('os')
    const { join } = await import('path')
    const checksDir = mkdtempSync(join(tmpdir(), 'ci-checks-'))
    mkdirSync(join(checksDir, '.github'))
    writeFileSync(join(checksDir, '.github', 'required-checks.json'), JSON.stringify({ checks: [{ name: 'Secret scan', where: 'ci' }] }))

    const gateContext = async () => ({ repo: 'other/repo', clone: checksDir, base: 'main', runTests: vi.fn() })

    await expect(mergePr(
      'https://github.com/other/repo/pull/1', exec, noopRebuild, noopRedispatch,
      shouldGateMerge, rebaseAndRetestFn, vi.fn(), vi.fn(),
      { gateContext, waitForRequiredChecksFn }
    )).rejects.toMatchObject({ payload: { code: 'GATE_INFRA' } })
  })
})
