// Approve on a draft mock-up PR (marvin#729): the pre-check that tells "start the build" from "merge", and the build
// start. #1666 review: the old file never imported the handler; these run the real code (draft_mockup.js, which
// index.js calls) with a fake exec.
import { describe, it, expect, vi } from 'vitest'
import { draftMockupCheck, handleDraftMockupApproval } from '../webhook-server/draft_mockup.js'

const PR = 'https://github.com/G-Eskayo/marvin/pull/1666'
const view = (pr) => vi.fn(async (cmd, args) => {
  if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') return { stdout: JSON.stringify(pr) }
  throw new Error('unexpected ' + args.join(' '))
})

describe('draftMockupCheck: is this Approve a build start or a merge?', () => {
  it('a draft whose body marks a mock-up: build start', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: 'x <!-- marvin:mockup docs/design/729/index.html -->', files: [] })))
      .toEqual({ mockup: true })
  })

  it('a draft that adds a docs/design page: build start', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: 'x', files: [{ path: 'docs/design/729/index.html' }] }))).toEqual({ mockup: true })
  })

  it('a marker inside a code block is an example, not a mock-up', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: '```\n<!-- marvin:mockup a/index.html -->\n```', files: [] }))).toEqual({ mockup: false })
  })

  it('a ready PR, even with mock-ups: a merge', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: false, body: '<!-- marvin:mockup a/index.html -->', files: [] }))).toEqual({ mockup: false })
  })

  it.each([
    ['gh fails (network, auth, timeout)', vi.fn(async () => { throw new Error('timeout') })],
    ['gh answers junk', vi.fn(async () => ({ stdout: 'not json' }))]
  ])('%s: refused (503, dependency failure), never merged', async (_, exec) => {
    const out = await draftMockupCheck(PR, exec)
    expect(out.refuse).toMatchObject({ status: 503, body: { merged: false, dependency_failure: true } })
  })
})

describe('handleDraftMockupApproval: starts the build once', () => {
  const world = ({ labels = [], body = 'Part of G-Eskayo/marvin#729', isDraft = true } = {}) => {
    const calls = []
    const exec = vi.fn(async (cmd, args) => {
      calls.push(args.join(' '))
      if (args[0] === 'pr' && args[1] === 'view') return { stdout: JSON.stringify({ body, isDraft }) }
      if (args[0] === 'issue' && args[1] === 'view') return { stdout: JSON.stringify({ labels: labels.map((name) => ({ name })) }) }
      return { stdout: '' }
    })
    return { exec, calls, reply: { result: vi.fn() }, trigger: vi.fn() }
  }

  it('labels the ticket approved-look, comments once, starts a scan', async () => {
    const w = world()
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    expect(w.calls).toContain('issue edit 729 --repo G-Eskayo/marvin --add-label approved-look')
    expect(w.calls.filter((c) => c.startsWith('pr comment'))).toHaveLength(1)
    expect(w.trigger).toHaveBeenCalledTimes(1)
    expect(w.reply.result).toHaveBeenCalledWith(200, expect.objectContaining({ buildStarted: true, ticket: '729' }))
  })

  it('approved twice: no second label, comment or scan', async () => {
    const w = world({ labels: ['approved-look'] })
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    expect(w.calls.some((c) => c.startsWith('issue edit') || c.startsWith('pr comment'))).toBe(false)
    expect(w.trigger).not.toHaveBeenCalled()
    expect(w.reply.result).toHaveBeenCalledWith(200, expect.objectContaining({ buildStarted: true }))
  })

  it("a ticket in another repo is labelled in that repo", async () => {
    const w = world({ body: 'Part of G-Eskayo/clarity-captions#12' })
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    expect(w.calls).toContain('issue edit 12 --repo G-Eskayo/clarity-captions --add-label approved-look')
  })

  it('no ticket named in the PR: 400, nothing labelled', async () => {
    const w = world({ body: 'no ticket here' })
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    expect(w.reply.result).toHaveBeenCalledWith(400, expect.anything())
    expect(w.calls.some((c) => c.startsWith('issue edit'))).toBe(false)
  })

  it('a scan that fails to start never fails the approval', async () => {
    const w = world()
    w.trigger.mockImplementation(() => { throw new Error('no pipeline') })
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    expect(w.reply.result).toHaveBeenCalledWith(200, expect.anything())
  })
})
