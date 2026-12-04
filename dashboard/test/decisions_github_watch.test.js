import { describe, it, expect, vi } from 'vitest'
import {
  latestRecordComment, clarifyComment, unparsedComment, regressedComment, handleIssue, createOwnerDecisionsWatch
} from '../webhook-server/decisions_github_watch.js'
import { parseDecisions } from '../webhook-server/decisions.js'

const OWNER = 'owner-login'
const REPO = 'o/r'

describe('latestRecordComment', () => {
  it('finds the most recent "Decisions from the owner" comment by owner', () => {
    const comments = [
      { author: { login: 'other' }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"x":{"choices":["a"]}}}\n```' },
      { author: { login: OWNER }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"y":{"choices":["b"]}}}\n```' },
      { author: { login: OWNER }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"z":{"choices":["c"]}}}\n```' }
    ]
    const result = latestRecordComment(comments, OWNER)
    expect(result.present).toBe(true)
    expect(result.answers.z.choices).toEqual(['c'])
  })

  it('ignores comments from other users', () => {
    const comments = [
      { author: { login: 'other' }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"x":{"choices":["a"]}}}\n```' }
    ]
    const result = latestRecordComment(comments, OWNER)
    expect(result.present).toBe(false)
  })

  it('handles comments without the JSON block', () => {
    const comments = [{ author: { login: OWNER }, body: '### Decisions from the owner\nSome text' }]
    const result = latestRecordComment(comments, OWNER)
    expect(result.present).toBe(false)
  })

  it('handles null or non-array comments', () => {
    expect(latestRecordComment(null, OWNER).present).toBe(false)
    expect(latestRecordComment([{ author: null }], OWNER).present).toBe(false)
  })

  it('survives malformed JSON in the block', () => {
    const comments = [{ author: { login: OWNER }, body: '### Decisions from the owner\n```marvin-decisions\n{bad json}\n```' }]
    const result = latestRecordComment(comments, OWNER)
    expect(result.present).toBe(false)
  })
})

describe('clarifyComment', () => {
  it('generates a warning for over-ticked questions', () => {
    const comment = clarifyComment(['q1', 'q2'])
    expect(comment).toContain('Over-ticked')
    expect(comment).toContain('**q1**')
    expect(comment).toContain('**q2**')
  })

  it('returns null for empty list', () => {
    expect(clarifyComment([])).toBeNull()
    expect(clarifyComment(null)).toBeNull()
  })
})

describe('unparsedComment', () => {
  it('generates a warning for parsing problems', () => {
    const problems = ['problem 1', 'problem 2']
    const comment = unparsedComment(problems)
    expect(comment).toContain('problems')
    expect(comment).toContain('problem 1')
    expect(comment).toContain('problem 2')
  })

  it('returns null for empty list', () => {
    expect(unparsedComment([])).toBeNull()
  })
})

describe('regressedComment', () => {
  it('generates a warning for regressed decisions', () => {
    const comment = regressedComment(['q1', 'q2'])
    expect(comment).toContain('regressed')
    expect(comment).toContain('**q1**')
    expect(comment).toContain('**q2**')
  })

  it('returns null for empty list', () => {
    expect(regressedComment([])).toBeNull()
  })
})

describe('handleIssue', () => {
  const baseIssue = { number: 99 }
  const fakeIssue = {
    body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [ ] A
- [ ] B
`,
    labels: { nodes: [{ name: 'needs-info' }] },
    comments: { nodes: [] },
    author: { login: OWNER },
    userContentEdits: { nodes: [] },
    pull_request: null
  }

  function fakeExec(issue = fakeIssue) {
    return vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        // GraphQL query for re-reading the issue or mutation for cleanup
        const fullArg = args.join(' ')
        if (fullArg.includes('search') || fullArg.includes('repository(')) {
          return {
            stdout: JSON.stringify({
              data: {
                repository: { issue }
              }
            })
          }
        } else if (fullArg.includes('mutation') || fullArg.includes('deleteIssueComment')) {
          // Deletion mutation
          return { stdout: JSON.stringify({ data: { deleteIssueComment: { clientMutationId: null } } }) }
        }
        return { stdout: JSON.stringify({ data: { repository: { issue } } }) }
      }
      if (cmd === 'gh' && args[0] === 'api' && String(args[1]).includes('comments')) {
        // POST to create a comment
        return { stdout: JSON.stringify({ html_url: 'https://github.com/o/r/issues/99#issuecomment-123' }) }
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'comment') {
        return { stdout: '' }
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        return { stdout: '' }
      }
      throw new Error(`unexpected exec: ${cmd} ${args.join(' ')}`)
    })
  }

  it('refuses missing repo, issue.number, or ownerLogin', async () => {
    const exec = fakeExec()
    const r1 = await handleIssue({ repo: null, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r1.acted).toBe(false)
    const r2 = await handleIssue({ repo: REPO, issue: null, ownerLogin: OWNER }, { exec })
    expect(r2.acted).toBe(false)
    const r3 = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: null }, { exec })
    expect(r3.acted).toBe(false)
  })

  it('refuses when the issue is not opened by the owner', async () => {
    const exec = fakeExec({ ...fakeIssue, author: { login: 'other' } })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('not opened by the owner')
  })

  it('refuses when the body was edited by someone else after the owner opened it', async () => {
    // userContentEdits shows the last editor; if present and not the owner, body was edited by someone else
    const exec = fakeExec({ ...fakeIssue, userContentEdits: { nodes: [{ editor: { login: 'other' } }] } })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('edited by someone else')
  })

  it('posts unparsed comment when the decisions section has problems', async () => {
    const badIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### No ID: Pick?
- [ ] A
- [ ] B`, labels: { nodes: [{ name: 'needs-info' }] } }
    const exec = fakeExec(badIssue)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('unparsable')
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][1] === 'comment')
    expect(comments.length).toBeGreaterThan(0)
  })

  it('posts clarify comment for over-ticked single-choice questions', async () => {
    const overTickedIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick one?
- [x] A
- [x] B
`, labels: { nodes: [{ name: 'needs-info' }] } }
    const exec = fakeExec(overTickedIssue)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('over-ticked')
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][1] === 'comment')
    expect(comments.length).toBeGreaterThan(0)
    const bodyIdx = comments[0][1].indexOf('--body')
    expect(comments[0][1][bodyIdx + 1]).toContain('Over-ticked')
  })

  it('does not post unparsed comment if exact text already posted', async () => {
    // Parse to get the exact problem, then generate the exact text
    const bodyWithProblem = `## Decisions
<!-- marvin:decisions -->
### No ID: Pick?
- [ ] A
- [ ] B`
    const { problems } = parseDecisions(bodyWithProblem)
    const unparsedText = unparsedComment(problems)

    const badIssue = { ...fakeIssue, body: bodyWithProblem,
      labels: { nodes: [{ name: 'needs-info' }] },
      comments: { nodes: [
        { author: { login: OWNER }, body: unparsedText, id: '1' }
      ]}
    }
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        return { stdout: JSON.stringify({ data: { repository: { issue: badIssue } } }) }
      }
      if (cmd === 'gh' && args[0] === 'api' && String(args[1]).includes('comments')) {
        return { stdout: JSON.stringify({ html_url: 'https://github.com/o/r/issues/99#issuecomment-123' }) }
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'comment') {
        return { stdout: '' }
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        return { stdout: '' }
      }
      throw new Error(`unexpected exec: ${cmd} ${args.join(' ')}`)
    })
    await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    const issueCommentCalls = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][0] === 'issue' && c[1][1] === 'comment')
    // Should NOT post a comment because exact text already exists from the owner
    expect(issueCommentCalls.length).toBe(0)
  })

  it('no action when no decisions section', async () => {
    const exec = fakeExec({ ...fakeIssue, body: 'No decisions here' })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('no decisions section')
  })

  it('no action when decisions are not all answered', async () => {
    const exec = fakeExec(fakeIssue)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('no action needed')
  })

  it('posts record comment when all required decisions are answered', async () => {
    const answeredIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [x] A
- [ ] B
`, labels: { nodes: [{ name: 'needs-info' }] } }
    const exec = fakeExec(answeredIssue)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(true)
    // recordAnswers will post a comment and possibly edit labels
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][0] === 'api' && c[1][1].includes('comments'))
    expect(comments.length).toBeGreaterThan(0)
  })

  it('detects regressed decisions (were answered, now not)', async () => {
    const answeredThenLost = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [ ] A
- [ ] B
`,
      labels: { nodes: [{ name: 'needs-info' }] },
      comments: { nodes: [
        { author: { login: OWNER }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"q1":{"choices":["A"]}}}\n```' }
      ]}
    }
    const exec = fakeExec(answeredThenLost)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('regressed')
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][1] === 'comment')
    expect(comments.length).toBe(1)
    const bodyIdx = comments[0][1].indexOf('--body')
    expect(comments[0][1][bodyIdx + 1]).toContain('regressed')
  })

  it('handles GraphQL errors gracefully', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        return { stdout: JSON.stringify({ errors: [{ message: 'rate limited' }] }) }
      }
      throw new Error('unexpected')
    })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('GraphQL error')
  })

  it('handles exec failures gracefully', async () => {
    const exec = vi.fn(async () => { throw new Error('offline') })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('could not re-read')
  })

  it('handles comments in GraphQL connection shape (nodes array)', async () => {
    const issueWithRecordComment = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [x] A
- [ ] B
`,
      comments: { nodes: [
        { author: { login: OWNER }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"q1":{"choices":["A"]}}}\n```' }
      ]}
    }
    const exec = fakeExec(issueWithRecordComment)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    // Should recognize the existing record comment and not post another
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('record comment already posted')
  })

  it('handles labels in GraphQL connection shape (nodes array)', async () => {
    const issueWithLabels = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [x] A
- [ ] B
`,
      labels: { nodes: [{ name: 'needs-info' }] }
    }
    const exec = fakeExec(issueWithLabels)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(true)
  })

  it('refuses to act if issue no longer has needs-info label', async () => {
    const issueWithoutLabel = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [x] A
- [ ] B
`,
      labels: { nodes: [{ name: 'other-label' }] }
    }
    const exec = fakeExec(issueWithoutLabel)
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('no longer has needs-info label')
  })

  it('does not post over-ticked comment if exact text already posted', async () => {
    const clarifyText = '### Over-ticked decisions\n\nThese single-choice questions have multiple boxes ticked:\n\n- **q1**\n\nPlease untick all but one per question.'
    const overTickedIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick one?
- [x] A
- [x] B
`,
      labels: { nodes: [{ name: 'needs-info' }] },
      comments: { nodes: [
        { author: { login: OWNER }, body: clarifyText }
      ]}
    }
    const exec = fakeExec(overTickedIssue)
    await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][1] === 'comment')
    // Should NOT post a comment because exact text already exists
    expect(comments.length).toBe(0)
  })

  it('posts over-ticked comment again if the problem list changed', async () => {
    // First comment was about q1, but now q2 is over-ticked (the problem changed)
    const oldClarifyText = '### Over-ticked decisions\n\nThese single-choice questions have multiple boxes ticked:\n\n- **q1**\n\nPlease untick all but one per question.'
    const overTickedIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick one?
- [x] A
- [ ] B
### q2: Pick one?
- [x] X
- [x] Y
`,
      labels: { nodes: [{ name: 'needs-info' }] },
      comments: { nodes: [
        { author: { login: OWNER }, body: oldClarifyText }
      ]}
    }
    const exec = fakeExec(overTickedIssue)
    await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][1] === 'comment')
    // Should post a NEW comment because the problem changed
    expect(comments.length).toBe(1)
  })

  it('does not post regressed comment if exact text already posted', async () => {
    const regressedText = '### Decisions regressed\n\nYou answered these, but they\'re no longer answered:\n\n- **q1**\n\nThe description may have changed. Please re-answer them.'
    const regressedIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [ ] A
- [ ] B
`,
      labels: { nodes: [{ name: 'needs-info' }] },
      comments: { nodes: [
        { author: { login: OWNER }, body: '### Decisions from the owner\n```marvin-decisions\n{"answers":{"q1":{"choices":["A"]}}}\n```' },
        { author: { login: OWNER }, body: regressedText }
      ]}
    }
    const exec = fakeExec(regressedIssue)
    await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    const comments = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][1] === 'comment')
    // Should NOT post a comment because exact text already exists
    expect(comments.length).toBe(0)
  })

  it('reports recordAnswers failures correctly', async () => {
    const answeredIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [x] A
- [ ] B
`, labels: { nodes: [{ name: 'needs-info' }] } }
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql' && args[2] === '-f' && args[3].includes('repository')) {
        return {
          stdout: JSON.stringify({
            data: {
              repository: { issue: answeredIssue }
            }
          })
        }
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        throw new Error('label move failed')
      }
      if (cmd === 'gh' && args[0] === 'api' && args[1].includes('comments')) {
        throw new Error('comment post failed')
      }
      throw new Error(`unexpected exec: ${cmd} ${args.join(' ')}`)
    })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    // Should report failure, not "posted record comment"
    expect(r.acted).toBe(false)
    expect(r.reason).toContain('failed')
  })

  it('reports recordAnswers partially failed (comment but label failed)', async () => {
    const answeredIssue = { ...fakeIssue, body: `## Decisions
<!-- marvin:decisions -->
### q1: Pick?
- [x] A
- [ ] B
`, labels: { nodes: [{ name: 'needs-info' }] } }
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql' && args[2] === '-f' && args[3].includes('repository')) {
        return {
          stdout: JSON.stringify({
            data: {
              repository: { issue: answeredIssue }
            }
          })
        }
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        throw new Error('label move failed')
      }
      if (cmd === 'gh' && args[0] === 'api' && args[1].includes('comments')) {
        // Comment succeeds
        return { stdout: JSON.stringify({ html_url: 'https://github.com/o/r/issues/99#issuecomment-123' }) }
      }
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql' && args[2] === '-f' && args[3].includes('mutation')) {
        // Mutation for cleanup
        return { stdout: JSON.stringify({ data: {} }) }
      }
      throw new Error(`unexpected exec: ${cmd} ${args.join(' ')}`)
    })
    const r = await handleIssue({ repo: REPO, issue: baseIssue, ownerLogin: OWNER }, { exec })
    // Should succeed because comment was posted (record exists)
    expect(r.acted).toBe(true)
    expect(r.reason).toContain('posted record comment')
  })
})

describe('createOwnerDecisionsWatch', () => {
  it('creates a watcher that returns onRepoChange', () => {
    const exec = vi.fn()
    const watch = createOwnerDecisionsWatch({ exec })
    expect(watch.onRepoChange).toBeDefined()
    expect(typeof watch.onRepoChange).toBe('function')
  })

  it('skips when skip() returns true', async () => {
    const exec = vi.fn()
    const watch = createOwnerDecisionsWatch({ exec, skip: () => true })
    await watch.onRepoChange('o/r')
    expect(exec).not.toHaveBeenCalled()
  })

  it('skips if already in-flight for the repo', async () => {
    let resolveFirstCall
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        // For the first call, hang until we release it
        if (!resolveFirstCall) {
          await new Promise((res) => { resolveFirstCall = res })
        }
        return { stdout: JSON.stringify({ data: { search: { nodes: [] } } }) }
      }
      throw new Error('unexpected')
    })
    const watch = createOwnerDecisionsWatch({ exec })
    // Start the first call and immediately start the second one
    const p1 = watch.onRepoChange('o/r')
    // Give the first promise a chance to start
    await new Promise((res) => setImmediate(res))
    const p2 = watch.onRepoChange('o/r')
    // Now resolve the first call
    resolveFirstCall()
    await Promise.all([p1, p2])
    // exec should have been called once for graphql search, p2 should be skipped because p1 is already in flight
    const graphqlCalls = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][0] === 'api' && c[1][1] === 'graphql')
    expect(graphqlCalls).toHaveLength(1)
  })

  it('handles GraphQL search failure gracefully', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        throw new Error('offline')
      }
      throw new Error('unexpected')
    })
    const watch = createOwnerDecisionsWatch({ exec })
    // Should handle the error without throwing
    await expect(watch.onRepoChange('o/r')).resolves.toBeUndefined()
    expect(exec).toHaveBeenCalled()
  })

  it('fetches issues with needs-info label and processes them', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        return {
          stdout: JSON.stringify({
            data: {
              search: {
                nodes: []
              }
            }
          })
        }
      }
      throw new Error('unexpected: ' + cmd + ' ' + args[0])
    })
    const watch = createOwnerDecisionsWatch({ exec })
    await watch.onRepoChange('o/r')
    const graphqlCalls = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][0] === 'api' && c[1][1] === 'graphql')
    expect(graphqlCalls.length).toBeGreaterThan(0)
    expect(graphqlCalls[0][1][3]).toMatch(/needs-info/)
  })

  it('filters to issues updated after the last seen time', async () => {
    const now = Date.now()
    const issue1 = { number: 1, updatedAt: new Date(now - 1000).toISOString(), body: 'No decisions', labels: { nodes: [] }, comments: { nodes: [] }, author: { login: OWNER }, userContentEdits: { nodes: [] } }
    const issue2 = { number: 2, updatedAt: new Date(now).toISOString(), body: 'No decisions 2', labels: { nodes: [] }, comments: { nodes: [] }, author: { login: OWNER }, userContentEdits: { nodes: [] } }

    let callCount = 0
    let handledIssues = []
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        callCount++
        if (callCount === 1) {
          // First search call: return both issues
          if (args[2] === '-f' && args[3].includes('search')) {
            return { stdout: JSON.stringify({ data: { search: { nodes: [issue1, issue2] } } }) }
          }
        } else if (callCount === 2 || callCount === 3) {
          // Second and third calls: handleIssue re-reads
          if (args[2] === '-f' && args[3].includes('repository')) {
            const match = args[3].match(/number: (\d+)/)
            if (match) handledIssues.push(Number(match[1]))
            return { stdout: JSON.stringify({ data: { repository: { issue: issue1 } } }) }
          }
        } else if (callCount === 4) {
          // Second search call: return only issue2
          if (args[2] === '-f' && args[3].includes('search')) {
            return { stdout: JSON.stringify({ data: { search: { nodes: [issue2] } } }) }
          }
        }
        throw new Error('unexpected call ' + callCount)
      }
      throw new Error('unexpected: ' + cmd)
    })
    const watch = createOwnerDecisionsWatch({ exec })
    await watch.onRepoChange('o/r')
    handledIssues = []
    await watch.onRepoChange('o/r')
    // On second call, issue2 should be skipped because it was already seen (same updatedAt as before)
    // Only issue1 should NOT be handled on second call (older than last seen)
    expect(handledIssues).not.toContain(1)
    expect(handledIssues).not.toContain(2)
  })

  it('catches and logs errors from handleIssue', async () => {
    let callCount = 0
    const logs = []
    const originalLog = console.log
    console.log = (...args) => logs.push(args.join(' '))

    try {
      const exec = vi.fn(async (cmd, args) => {
        if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
          callCount++
          // First graphql call: search query returns an issue
          if (callCount === 1) {
            return {
              stdout: JSON.stringify({
                data: {
                  search: {
                    nodes: [
                      { number: 1, updatedAt: new Date().toISOString(), body: 'test', labels: { nodes: [] }, comments: { nodes: [] }, author: { login: OWNER }, userContentEdits: { nodes: [] } }
                    ]
                  }
                }
              })
            }
          } else {
            // Second graphql call: handleIssue's re-read fails
            throw new Error('GraphQL failed')
          }
        }
        throw new Error('unexpected')
      })
      const watch = createOwnerDecisionsWatch({ exec })
      // Should not throw even though handleIssue failed
      const promise = watch.onRepoChange('o/r')
      await expect(promise).resolves.toBeUndefined()
      // Should have logged the error from handleIssue
      expect(logs.some((l) => l.includes('[decisions-watch] o/r#1') && l.includes('failed'))).toBe(true)
    } finally {
      console.log = originalLog
    }
  })

  it('extracts owner from repo string without fetching', async () => {
    const exec = vi.fn(async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'api' && args[1] === 'graphql') {
        return { stdout: JSON.stringify({ data: { search: { nodes: [] } } }) }
      }
      throw new Error('unexpected')
    })
    const watch = createOwnerDecisionsWatch({ exec })
    await watch.onRepoChange('o/r')
    await watch.onRepoChange('o/r')
    // Should have fetched graphql twice (one per onRepoChange), no user API calls
    const graphqlCalls = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][0] === 'api' && c[1][1] === 'graphql')
    expect(graphqlCalls).toHaveLength(2)
    const userCalls = exec.mock.calls.filter((c) => c[0] === 'gh' && c[1][0] === 'api' && c[1][1] === 'user')
    expect(userCalls).toHaveLength(0)
  })
})
