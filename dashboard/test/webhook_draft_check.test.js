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

  it('files with design page but other files too: not a mockup (only design files allowed)', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: 'x', files: [{ path: 'docs/design/729/index.html' }, { path: 'README.md' }] })))
      .toEqual({ mockup: false })
  })

  it('empty files array: not a mockup', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: 'x', files: [] })))
      .toEqual({ mockup: false })
  })

  it('only design files but no index.html: not a mockup', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: 'x', files: [{ path: 'docs/design/729/styles.css' }] })))
      .toEqual({ mockup: false })
  })

  it('only design files with index.html: build start', async () => {
    expect(await draftMockupCheck(PR, view({ isDraft: true, body: 'x', files: [{ path: 'docs/design/729/index.html' }, { path: 'docs/design/729/styles.css' }] })))
      .toEqual({ mockup: true })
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

  it('a ticket in another repo is labelled in that repo', async () => {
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

  it('label check is case-insensitive: mixed case label already set', async () => {
    const w = world({ labels: ['Approved-Look'] })
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    expect(w.calls.some((c) => c.startsWith('issue edit') || c.startsWith('pr comment'))).toBe(false)
    expect(w.reply.result).toHaveBeenCalledWith(200, expect.objectContaining({ buildStarted: true }))
  })

  it('issue view read fails (stale ticket): error includes "Couldn\'t label the ticket" prefix', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') return { stdout: JSON.stringify({ body: 'Part of G-Eskayo/marvin#729', isDraft: true }) }
      if (args[0] === 'issue' && args[1] === 'view') throw new Error('repository or issue not found')
      return { stdout: '' }
    })
    const reply = { result: vi.fn() }
    await handleDraftMockupApproval(PR, 'you', reply, { exec })
    expect(reply.result).toHaveBeenCalledWith(500, expect.objectContaining({ error: expect.stringContaining("Couldn't label the ticket") }))
  })

  it('label not found: creates it via addLabelOrCreate', async () => {
    const calls = []
    const exec = vi.fn(async (cmd, args) => {
      calls.push(args.join(' '))
      if (args[0] === 'pr' && args[1] === 'view') return { stdout: JSON.stringify({ body: 'Part of G-Eskayo/marvin#729', isDraft: true }) }
      if (args[0] === 'issue' && args[1] === 'view') return { stdout: JSON.stringify({ labels: [] }) }
      // Simulate label not found, then success on retry
      if (args[0] === 'issue' && args[1] === 'edit' && calls.filter((c) => c.startsWith('issue edit')).length === 1) {
        throw new Error('label not found')
      }
      return { stdout: '' }
    })
    const w = world()
    w.exec = exec
    w.calls = calls
    await handleDraftMockupApproval(PR, 'you', w.reply, { exec: w.exec, trigger: w.trigger })
    // Should attempt create and retry
    expect(calls.filter((c) => c.startsWith('label create')).length).toBe(1)
    expect(w.reply.result).toHaveBeenCalledWith(200, expect.anything())
  })

  it('label operation error is tagged and shown with "Couldn\'t label" prefix', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') return { stdout: JSON.stringify({ body: 'Part of G-Eskayo/marvin#729', isDraft: true }) }
      if (args[0] === 'issue' && args[1] === 'view') return { stdout: JSON.stringify({ labels: [] }) }
      if (args[0] === 'issue' && args[1] === 'edit') throw new Error('repository not found')
      return { stdout: '' }
    })
    const reply = { result: vi.fn() }
    await handleDraftMockupApproval(PR, 'you', reply, { exec })
    expect(reply.result).toHaveBeenCalledWith(500, expect.objectContaining({ error: expect.stringContaining("Couldn't label the ticket") }))
  })

  it('PR comment fails after label succeeds: error includes "Failed to process" not "Couldn\'t label"', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (args[0] === 'pr' && args[1] === 'view') return { stdout: JSON.stringify({ body: 'Part of G-Eskayo/marvin#729', isDraft: true }) }
      if (args[0] === 'issue' && args[1] === 'view') return { stdout: JSON.stringify({ labels: [] }) }
      if (args[0] === 'pr' && args[1] === 'comment') throw new Error('comment rate limit exceeded')
      return { stdout: '' }
    })
    const reply = { result: vi.fn() }
    await handleDraftMockupApproval(PR, 'you', reply, { exec })
    expect(reply.result).toHaveBeenCalledWith(500, expect.objectContaining({
      error: expect.stringContaining('Failed to process approved-look')
    }))
    expect(reply.result).not.toHaveBeenCalledWith(500, expect.objectContaining({
      error: expect.stringContaining("Couldn't label the ticket")
    }))
  })
})
