import { describe, it, expect } from 'vitest'
import { describePrState } from '../src/lib/prState.js'

const ready = { sentBack: false, conflicts: false, checks: { state: 'passing', failing: [], pending: [] }, waitingOn: [], baseProblem: null }
const state = (over = {}, ui = {}) => describePrState({ ...ready, ...over }, { status: 'idle', errorMessage: null, ...ui })

describe('describePrState: one headline, only the buttons that make sense', () => {
  it('a clean PR is ready: approve and deny both available', () => {
    const s = state()
    expect(s).toMatchObject({ kind: 'ready', approve: 'enabled', deny: 'enabled' })
    expect(s.note).toBe('GitHub checks passed')
  })

  it('merging says so, and hides the buttons you cannot use mid-merge', () => {
    expect(state({}, { status: 'approving' })).toMatchObject({ kind: 'merging', approve: 'hidden', deny: 'hidden' })
  })

  it('SENT BACK wins over everything else, so "nothing to approve" is never next to "approve once checks finish"', () => {
    const s = state({ sentBack: true, checks: { state: 'pending', failing: [], pending: ['App builds'] }, conflicts: true })
    expect(s.kind).toBe('sent-back')
    expect(s.approve).toBe('hidden')
    expect(s.detail).toMatch(/nothing to approve/i)
    expect(s.detail).not.toMatch(/approve once|checks finish|still running/i)
    expect(s.actions.map((a) => a.id)).toContain('clearSentBack') // the way out when the label is wrong
  })

  it('a refusal left over from an earlier click is never shown on top of the state that caused it', () => {
    const s = state({ sentBack: true }, { status: 'error', errorMessage: 'SENT_BACK at request: this PR was sent back' })
    expect(s.kind).toBe('sent-back')
    expect(JSON.stringify(s)).not.toMatch(/Failed|SENT_BACK at request/)
  })

  it('and once that state clears, the stale refusal does not come back', () => {
    for (const code of ['SENT_BACK', 'CI_PENDING', 'CI_FAILED', 'WRONG_BASE', 'NO_UI_EVIDENCE', 'IMAGES_UNPINNED', 'DECISIONS_PENDING', 'DECISIONS_UNSTRUCTURED']) {
      expect(state({}, { status: 'error', errorMessage: `${code} at request: x` }).kind).toBe('ready')
    }
  })

  it('IMAGES_STALE is shown as its own blocked state because it cannot be re-verified live', () => {
    const s = state({}, { status: 'error', errorMessage: 'IMAGES_STALE at request: screenshots pinned to abc123 but SettingsView.swift changed in def456' })
    expect(s).toMatchObject({ kind: 'images-stale', tone: 'blocked', approve: 'enabled', deny: 'enabled' })
    expect(s.headline).toMatch(/Images are older than the latest change/i)
    expect(s.detail).toMatch(/SettingsView.swift changed/)
  })

  it('a real merge failure is shown, and the PR can be tried again', () => {
    const s = state({}, { status: 'error', errorMessage: 'MERGE_REFUSED at merging: GitHub refused it' })
    expect(s).toMatchObject({ kind: 'error', approve: 'enabled' })
    expect(s.detail).toMatch(/GitHub refused it/)
  })

  it('conflicts and failing checks are sent back automatically: no approve button, nothing to do', () => {
    expect(state({ conflicts: true })).toMatchObject({ kind: 'conflict', approve: 'hidden' })
    const f = state({ checks: { state: 'failing', failing: ['CaptionCore unit tests'], pending: [] } })
    expect(f).toMatchObject({ kind: 'checks-failed', approve: 'hidden' })
    expect(f.detail).toMatch(/CaptionCore unit tests/)
  })

  it('waiting on checks is shown as waiting: approve is visible but disabled, and says what it is waiting for', () => {
    const s = state({ checks: { state: 'pending', failing: [], pending: ['App builds (iOS Simulator)'] } })
    expect(s).toMatchObject({ kind: 'waiting-checks', approve: 'disabled', deny: 'enabled' })
    expect(s.detail).toMatch(/App builds/)
  })

  // marvin#555 (Gil, 2026-10-21): with each check known, the sentence gives way to the progress bar and drill-down.
  it('waiting on checks with per-check rows: no sentence, the progress view instead; Approve still disabled', () => {
    const runs = [{ name: 'a', status: 'passed', done: true }, { name: 'b', status: 'running', done: false }]
    const s = state({ checks: { state: 'pending', failing: [], pending: ['b'], runs } })
    expect(s).toMatchObject({ kind: 'waiting-checks', headline: 'Waiting for GitHub checks', approve: 'disabled', deny: 'enabled', detail: null, checkProgress: true })
  })

  it('failed checks keep their sentence and also offer the rows (no redesign of the failure state)', () => {
    const runs = [{ name: 'a', status: 'failed', done: true }]
    const f = state({ checks: { state: 'failing', failing: ['a'], pending: [], runs } })
    expect(f).toMatchObject({ kind: 'checks-failed', approve: 'hidden', checkProgress: true })
    expect(f.detail).toMatch(/^a\. It is sent back/)
  })

  it('no rows (older data, or an empty list): the old sentence, and no progress view', () => {
    expect(state({ checks: { state: 'pending', failing: [], pending: ['b'], runs: [] } })).toMatchObject({ checkProgress: false })
    expect(state({ checks: { state: 'pending', failing: [], pending: ['b'], runs: [] } }).detail).toMatch(/b still running/)
    expect(state({}).checkProgress).toBe(false)
  })

  it('marvin#231: an older PR on the same files no longer holds Approve; the merge queue orders them', () => {
    const s = state({ waitingOn: [{ number: 29, shared: ['ContentView.swift'] }] })
    expect(s).toMatchObject({ kind: 'ready', approve: 'enabled' })
  })

  it('marvin#231: a queued PR says it is in the merge queue, offers no second Approve, and keeps Deny', () => {
    const q = state({ mergeQueue: { queued: true, state: 'waiting', reason: "waits for #936 (it's built on it)" } })
    expect(q).toMatchObject({ kind: 'in-queue', tone: 'working', headline: 'Approved: in the merge queue', approve: 'hidden', deny: 'enabled' })
    expect(state({ mergeQueue: { queued: true, state: 'queued', reason: 'queued · 2nd · starts after #971' } }).kind).toBe('in-queue')
    expect(state({ mergeQueue: { queued: true, state: 'running', reason: 'merging now' } })).toMatchObject({ kind: 'merging', approve: 'hidden', deny: 'hidden' })
    // Not approved: the line is only a line; the card's own state is unchanged.
    expect(state({ mergeQueue: { queued: false, state: 'waiting', reason: "your answers aren't built yet" } }).kind).toBe('ready')
  })

  it('a queued PR that was sent back meanwhile says sent back, not queued', () => {
    expect(state({ sentBack: true, mergeQueue: { queued: true, state: 'waiting', reason: 'sent back for rework' } }).kind).toBe('sent-back')
  })

  it('a wrong base with no open parent PR is blocked and says what to do', () => {
    const s = state({ baseProblem: { base: 'feature/a', expected: 'main', parent: null } })
    expect(s).toMatchObject({ kind: 'wrong-base', approve: 'hidden' })
    expect(s.detail).toMatch(/Change its base to main/)
  })

  it('a GitHub outage says so, keeps Approve available, and does not blame the PR', () => {
    const s = state({}, { status: 'error', errorMessage: 'GITHUB_OUTAGE at merging: remote: Internal Server Error' })
    expect(s).toMatchObject({ kind: 'github-outage', approve: 'enabled', deny: 'enabled' })
    expect(s.headline).toMatch(/GitHub is having an outage/)
    expect(s.detail).toMatch(/nothing is wrong with this PR/i)
  })

  it('a previous "sent back for rework" result is shown once, as the PR\'s state, not as an error', () => {
    const s = state({}, { status: 'reengaged', errorMessage: 'REBASE_CONFLICT: ...' })
    expect(s.kind).toBe('sent-back-now')
    expect(s.approve).toBe('hidden')
  })

  // marvin#1183: conflict blockers are shown before merge queue state, even if queued
  it('test #1: conflict shows "Held: conflicts" headline', () => {
    const s = state({ conflicts: true })
    expect(s.kind).toBe('conflict')
    expect(s.headline).toBe('Held: conflicts with main')
  })

  it('test #2: conflict shown even when queued (blocker wins over queue state)', () => {
    const s = state({ conflicts: true, mergeQueue: { queued: true, state: 'waiting', reason: 'waits for a fix' } })
    expect(s.kind).toBe('conflict')
    expect(s.tone).toBe('blocked')
  })

  it('test #3: conflict with files shows them truncated in detail', () => {
    const s = state({ conflicts: true, rebase: { state: 'conflict', after: 970, files: ['a.js', 'b.js', 'c.js', 'd.js', 'e.js'] } })
    expect(s.detail).toMatch(/Since #970 merged it conflicts/)
    expect(s.detail).toMatch(/a\.js, b\.js, c\.js and 2 more/)
    expect(s.detail).not.toMatch(/d\.js.*e\.js/)
  })

  it('test #4: conflict with no rebase details omits the "since" clause', () => {
    const s = state({ conflicts: true, rebase: { state: 'clean', after: null, files: [] } })
    expect(s.detail).toMatch(/It can't merge as it is/)
    expect(s.detail).not.toMatch(/Since/)
  })

  it('test #8: conflict from mergeQueue.conflict is shown as PR blocker', () => {
    const s = state({ conflicts: false, mergeQueue: { conflict: true, queued: true, state: 'waiting' } })
    expect(s.kind).toBe('conflict')
  })

  it('test #9: conflict resolved once GitHub says it merges cleanly', () => {
    const s = state({ conflicts: false, rebase: { state: 'clean', after: null, files: [] }, mergeQueue: { queued: true, state: 'waiting' } })
    expect(s.kind).not.toBe('conflict')
    expect(s.kind).toBe('in-queue')
  })
})

import { clearSentBackLabel } from '../electron/main/mr_review.js'
describe('clearSentBackLabel: the way out when the label is wrong', () => {
  const URL = 'https://github.com/G-Eskayo/clarity-captions/pull/66'
  const world = (labels) => {
    const calls = []
    const exec = async (cmd, args) => {
      calls.push(args)
      if (args[0] === 'pr' && args.includes('body')) return { stdout: JSON.stringify({ body: 'Closes G-Eskayo/clarity-captions#27\n\nstuff' }) }
      if (args[0] === 'issue' && args[1] === 'view') return { stdout: JSON.stringify({ labels: labels.map((name) => ({ name })) }) }
      return { stdout: '' }
    }
    return { exec, calls }
  }

  it('removes the label from the PR\'s own ticket and leaves a comment saying who did it and why', async () => {
    const w = world(['ready-for-agent', 'needs-reengagement'])
    const r = await clearSentBackLabel(URL, w.exec)
    expect(r).toEqual({ cleared: true, ticket: 27 }) // the ticket, so the card can drop the label at once (local-first)
    const edit = w.calls.find((a) => a[1] === 'edit')
    expect(edit).toEqual(expect.arrayContaining(['27', '--repo', 'G-Eskayo/clarity-captions', '--remove-label', 'needs-reengagement']))
    expect(w.calls.some((a) => a[1] === 'comment')).toBe(true)
  })

  it('refuses while a rework is actually running (the ticket is claimed): clearing it would race the rebuild', async () => {
    const w = world(['needs-reengagement', 'claimed:mac-mini'])
    const r = await clearSentBackLabel(URL, w.exec)
    expect(r.cleared).toBe(false)
    expect(r.reason).toMatch(/rework is running|claimed by mac-mini/i)
    expect(w.calls.some((a) => a[1] === 'edit')).toBe(false)
  })

  it('says so when the ticket is not sent back at all', async () => {
    const r = await clearSentBackLabel(URL, world(['ready-for-agent']).exec)
    expect(r).toMatchObject({ cleared: false, reason: expect.stringMatching(/not sent back/i) })
  })

  it('says so when the PR has no ticket', async () => {
    const exec = async () => ({ stdout: JSON.stringify({ body: 'hand-made PR' }) })
    expect(await clearSentBackLabel(URL, exec)).toMatchObject({ cleared: false, reason: expect.stringMatching(/no ticket/i) })
  })
})

import { listPipelinePrs } from '../electron/main/mr_review.js'
describe('a sent-back PR says where its rework stands', () => {
  const basePr = { number: 172, title: 'Implement #143', url: 'u', repo: 'G-Eskayo/marvin', body: 'Closes G-Eskayo/marvin#143', files: [] }
  const status = { state: 'queued', headline: 'Queued: 6th of 9 waiting', detail: 'Nothing is running right now.', position: 6, of: 9 }

  it('the list attaches the status of the PR\'s own ticket, only for sent-back tickets', async () => {
    const list = await listPipelinePrs(async () => [basePr, { ...basePr, number: 5, body: 'Closes G-Eskayo/marvin#9' }], {
      sentBackTickets: async () => new Set(['G-Eskayo/marvin#143']),
      reworkStatus: async () => ({ 'G-Eskayo/marvin#143': status })
    })
    expect(list[0].rework).toEqual(status)
    expect(list[1].rework).toBeNull()
  })

  it('a failing status lookup never hides or breaks the PR', async () => {
    const list = await listPipelinePrs(async () => [basePr], {
      sentBackTickets: async () => new Set(['G-Eskayo/marvin#143']),
      reworkStatus: async () => { throw new Error('boom') }
    })
    expect(list[0].sentBack).toBe(true)
    expect(list[0].rework).toBeNull()
  })

  it('the card shows the status next to "sent back", whatever it is', () => {
    const s = describePrState({ ...ready, sentBack: true, rework: status }, { status: 'idle', errorMessage: null })
    expect(s.kind).toBe('sent-back')
    expect(s.rework).toEqual(status)
  })

  it('without a status it still says it is sent back, and admits it does not know where the rework is', () => {
    const s = describePrState({ ...ready, sentBack: true }, { status: 'idle', errorMessage: null })
    expect(s.rework).toBeNull()
    expect(s.detail).toMatch(/nothing to approve/i)
  })
})

import { getReworkStatus, clearReworkCache } from '../electron/main/rework.js'
describe('getReworkStatus', () => {
  it('caches for a minute, and a failing report means no status rather than an error', async () => {
    clearReworkCache()
    let calls = 0
    const run = async () => { calls++; return '{"o/r#1":{"state":"queued"}}' }
    expect(await getReworkStatus({ run, now: 1000 })).toEqual({ 'o/r#1': { state: 'queued' } })
    await getReworkStatus({ run, now: 30_000 })
    expect(calls).toBe(1)
    clearReworkCache()
    expect(await getReworkStatus({ run: async () => { throw new Error('boom') }, now: 1000 })).toEqual({})
  })
})

// #225: what the post-merge rebase found shows on the card before anyone presses Approve.
describe('describePrState: post-merge rebase', () => {
  const ready = { checks: { state: 'passing', failing: [], pending: [] }, waitingOn: [] }

  it('a PR rebased clean says so on the ready card', () => {
    const v = describePrState({ ...ready, rebase: { state: 'clean', after: 229, files: [] } })
    expect(v.kind).toBe('ready')
    expect(v.note).toBe('GitHub checks passed · still merges cleanly onto main after #229 merged')
  })

  it('a conflict names the files and the merge that caused it', () => {
    const v = describePrState({ ...ready, conflicts: true, rebase: { state: 'conflict', after: 229, files: ['a.js', 'b.js'] } })
    expect(v.kind).toBe('conflict')
    expect(v.detail).toContain('Since #229 merged it conflicts in a.js, b.js.')
  })

  it('tests failing after the rebase are shown, and Approve stays available', () => {
    const v = describePrState({ ...ready, rebase: { state: 'tests_failed', after: 229, files: [] } })
    expect(v).toMatchObject({ kind: 'tests-after-rebase', tone: 'wait', approve: 'enabled', headline: 'Tests fail on the latest main' })
    expect(v.detail).toContain('#229')
  })

  it('a PR stacked on an open parent is waiting, not an error, and can be approved: the queue merges its parent first (marvin#231)', () => {
    const s = state({ baseProblem: { base: 'ticket/215-parent', expected: 'main', parent: { number: 307, title: 'North stars single source' } } })
    expect(s).toMatchObject({ kind: 'stacked', tone: 'wait', approve: 'enabled' })
    expect(s.headline).toContain('#307 North stars single source')
    expect(s.detail).toMatch(/Approving queues it: it merges after #307/)
  })
})

describe('describePrState: a PR whose ticket is already closed (#326)', () => {
  it('says it is probably superseded and offers no Approve', () => {
    const v = describePrState({ ...ready, ticketClosed: true, ticketRef: 318 })
    expect(v.kind).toBe('ticket-closed')
    expect(v.headline).toMatch(/ticket is already closed/i)
    expect(v.detail).toMatch(/#318/)
    expect(v.approve).toBe('hidden')
  })

  it('the conflict message says the repair comes first', () => {
    const v = describePrState({ ...ready, conflicts: true })
    expect(v.detail).toMatch(/tries to resolve it automatically/)
  })
})

describe('describePrState: auto-merge shadow verdict (#341)', () => {
  it('says what auto-merge would do on a ready card', () => {
    const would = describePrState({ ...ready, autoMerge: { verdict: 'auto', reasons: [], score: 91 } })
    expect(would.note).toMatch(/Auto-merge \(shadow\): would merge \(tests caught 91% of planted bugs\)/)
    const wait = describePrState({ ...ready, autoMerge: { verdict: 'ask', reasons: ['bin/gh is core (always waits for Gil)'], score: null } })
    expect(wait.note).toMatch(/would wait for you: bin\/gh is core/)
  })
  it('no verdict yet says nothing', () => {
    expect(describePrState({ ...ready }).note || '').not.toMatch(/Auto-merge/)
  })
})

// The owner's answer on #767 (drafts): Approve is hidden on a draft until it's marked ready for review.
describe('describePrState: drafts (marvin#848)', () => {
  it('an otherwise ready draft says it is a draft and offers no Approve; Deny stays', () => {
    const s = state({ isDraft: true })
    expect(s).toMatchObject({ kind: 'draft', approve: 'hidden', deny: 'enabled' })
    expect(s.headline).toMatch(/draft/i)
    expect(s.detail).toMatch(/ready for review/)
  })
  it('a draft waiting on checks or decisions keeps its own story but still no Approve', () => {
    expect(state({ isDraft: true, checks: { state: 'pending', failing: [], pending: ['test'] } })).toMatchObject({ kind: 'waiting-checks', approve: 'hidden' })
    expect(state({ isDraft: true, decisions: { pending: ['names'], problems: [] } })).toMatchObject({ kind: 'decisions-pending', approve: 'hidden', deny: 'enabled' })
    expect(state({ isDraft: true }, { status: 'interrupted' })).toMatchObject({ approve: 'hidden' })
  })
  it('a merge already under way on a draft is shown as it is', () => {
    expect(state({ isDraft: true }, { status: 'approving' }).kind).toBe('merging')
    expect(state({ isDraft: true }, { status: 'queued' }).kind).toBe('queued')
  })
  it('a PR that is not a draft is unchanged', () => {
    expect(state({ isDraft: false })).toMatchObject({ kind: 'ready', approve: 'enabled' })
  })

  it('a draft with mockups and ready underlying state offers to approve the look', () => {
    const s = state({ isDraft: true, mockups: ['design-01.png'] })
    expect(s).toMatchObject({ kind: 'draft-mockup', approve: 'enabled', deny: 'enabled' })
    expect(s.headline).toMatch(/approve.*look|design/i)
    expect(s.detail).toMatch(/build/i)
  })

  it('a draft with mockups but not ready (checks pending) keeps the blocking reason', () => {
    const s = state({ isDraft: true, mockups: ['design-01.png'], checks: { state: 'pending', failing: [], pending: ['test'] } })
    expect(s.kind).toBe('waiting-checks')
    expect(s.approve).toBe('hidden')
  })

  it('a draft with mockups but not ready (decisions pending) keeps the blocking reason', () => {
    const s = state({ isDraft: true, mockups: ['design-01.png'], decisions: { pending: ['color'], problems: [] } })
    expect(s.kind).toBe('decisions-pending')
    expect(s.approve).toBe('hidden')
  })

  it('a draft with mockups but not ready (conflicts) keeps the blocking reason', () => {
    const s = state({ isDraft: true, mockups: ['design-01.png'], conflicts: true })
    expect(s.kind).toBe('conflict')
    expect(s.approve).toBe('hidden')
  })

  it('a draft without mockups keeps the original behavior even if the underlying state is ready', () => {
    const s = state({ isDraft: true, mockups: [] })
    expect(s.kind).toBe('draft')
    expect(s.approve).toBe('hidden')
  })

  it('a draft with mockups but no labels is still draft-mockup', () => {
    const s = state({ isDraft: true, mockups: ['design-01.png'], labels: [] })
    expect(s.kind).toBe('draft-mockup')
    expect(s.approve).toBe('enabled')
  })

  it('CRITICAL: a draft with mockups and ready underlying state does NOT stay draft-mockup after approval (must check ticket, not PR labels)', () => {
    // The bug: approved-look label is on the ticket, not the PR. After approval, the PR should NOT show "Approve the look?"
    // This test catches the case where pr.labels.includes('approved-look') is false (label is on ticket), so the card
    // incorrectly keeps showing "Approve the look?" even after MARVIN has labeled it.

    // Before approval: draft with mockups, no approved-look label yet, should offer to approve
    const beforeApproval = state({ isDraft: true, mockups: ['design-01.png'], labels: [] })
    expect(beforeApproval).toMatchObject({ kind: 'draft-mockup', approve: 'enabled' })

    // After approval: the ticket gets the approved-look label (not the PR), so pr.labels is still []
    // but we pass ticketLabels with the label included. Should NOT be draft-mockup anymore.
    const afterApproval = state({ isDraft: true, mockups: ['design-01.png'], labels: [] }, { ticketLabels: ['approved-look'] })
    expect(afterApproval).toMatchObject({ kind: 'draft', approve: 'hidden' })
  })
})
