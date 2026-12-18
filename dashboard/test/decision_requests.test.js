import { describe, it, expect, vi } from 'vitest'
import { isRequest, requestHash, queueDecisionRequest } from '../webhook-server/decision_requests.js'

const PR_URL = 'https://github.com/G-Eskayo/marvin/pull/71'

describe('isRequest', () => {
  it('recognizes a marker comment as a request', () => {
    expect(isRequest('Decisions requested from the owner.\n\nRequested decisions: color, size.')).toBe(true)
  })

  it('rejects non-request comments', () => {
    expect(isRequest('Denied by dashboard review.')).toBe(false)
  })

  it('handles null/empty input gracefully', () => {
    expect(isRequest(null)).toBe(false)
    expect(isRequest('')).toBe(false)
    expect(isRequest(undefined)).toBe(false)
  })

  it('rejects non-string input', () => {
    expect(isRequest(123)).toBe(false)
    expect(isRequest({})).toBe(false)
  })
})

describe('requestHash', () => {
  it('generates consistent hashes for the same input', () => {
    const h1 = requestHash(PR_URL, 42, ['color', 'size'])
    const h2 = requestHash(PR_URL, 42, ['color', 'size'])
    expect(h1).toBe(h2)
  })

  it('generates different hashes for different prUrls', () => {
    const h1 = requestHash(PR_URL, 42, ['color'])
    const h2 = requestHash('https://github.com/G-Eskayo/marvin/pull/72', 42, ['color'])
    expect(h1).not.toBe(h2)
  })

  it('generates different hashes for different ticket numbers', () => {
    const h1 = requestHash(PR_URL, 42, ['color'])
    const h2 = requestHash(PR_URL, 43, ['color'])
    expect(h1).not.toBe(h2)
  })

  it('generates the same hash regardless of question order', () => {
    const h1 = requestHash(PR_URL, 42, ['color', 'size'])
    const h2 = requestHash(PR_URL, 42, ['size', 'color'])
    expect(h1).toBe(h2)
  })

  it('handles empty questions list', () => {
    expect(() => requestHash(PR_URL, 42, [])).not.toThrow()
  })
})

describe('queueDecisionRequest', () => {
  it('queues a request and posts marker comments', async () => {
    // Mock exec to handle all gh commands
    const exec = vi.fn()
    exec.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        // No existing markers for idempotency check
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      if (cmd === 'gh' && (args[0] === 'pr' || args[0] === 'issue') && args[1] === 'comment') {
        // Comment posting - success
        return Promise.resolve({ stdout: '' })
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'view') {
        // For releaseClaim - return issue with no claimed labels
        return Promise.resolve({ stdout: JSON.stringify({ labels: [] }) })
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        // Label edit - success
        return Promise.resolve({ stdout: '' })
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    const result = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: ['color', 'size'], requestedFrom: 'owner' },
      { exec }
    )

    expect(result.queued).toBe(true)
    expect(result.hash).toBeDefined()
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'comment', PR_URL, '--body', expect.stringContaining('Decisions requested')])
    expect(exec).toHaveBeenCalledWith('gh', ['issue', 'comment', '42', '--repo', 'G-Eskayo/marvin', '--body', expect.stringContaining('Decisions requested')])
  })

  it('recognizes duplicate requests based on GitHub marker comments', async () => {
    // First call: no marker exists
    const exec1 = vi.fn()
    exec1.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      if (cmd === 'gh' && (args[0] === 'pr' || args[0] === 'issue') && args[1] === 'comment') {
        return Promise.resolve({ stdout: '' })
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ labels: [] }) })
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        return Promise.resolve({ stdout: '' })
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    const result1 = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: ['color', 'size'] },
      { exec: exec1 }
    )

    // Second call: marker now exists on GitHub
    const exec2 = vi.fn()
    exec2.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        // Marker now exists
        return Promise.resolve({
          stdout: JSON.stringify({
            comments: [
              { id: 1, body: 'Decisions requested from the owner.\n\nRequested decisions: color, size.' }
            ]
          })
        })
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    const result2 = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: ['size', 'color'] },
      { exec: exec2 }
    )

    expect(result1.queued).toBe(true)
    expect(result2.queued).toBe(true)
    expect(result2.duplicate).toBe(true)
    expect(result1.hash).toBe(result2.hash)
    // Second call should check for marker but not post comments since it already exists
    expect(exec2).toHaveBeenCalledWith('gh', ['pr', 'view', PR_URL, '--json', 'comments'])
    const commentCalls = exec2.mock.calls.filter(call => call[1][1] === 'comment')
    expect(commentCalls.length).toBe(0)
  })

  it('rejects requests with no questions', async () => {
    const result = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: [] },
      { exec: vi.fn() }
    )

    expect(result.queued).toBe(false)
    expect(result.error).toMatch(/no questions/)
  })

  it('rejects requests with no prUrl', async () => {
    const result = await queueDecisionRequest(
      { ticketNumber: 42, questions: ['color'] },
      { exec: vi.fn() }
    )

    expect(result.queued).toBe(false)
    expect(result.error).toMatch(/missing prUrl/)
  })

  it('fails when PR marker comment post fails', async () => {
    const exec = vi.fn()
    exec.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'comment') {
        return Promise.reject(new Error('failed to post PR comment'))
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    const result = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: ['color'] },
      { exec }
    )

    expect(result.queued).toBe(false)
    expect(result.error).toMatch(/Failed to post marker comment to PR/)
  })

  it('fails when ticket comment post fails', async () => {
    const exec = vi.fn()
    exec.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'comment') {
        return Promise.resolve({ stdout: '' })
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'comment') {
        return Promise.reject(new Error('failed to post ticket comment'))
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    const result = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: ['color'] },
      { exec }
    )

    expect(result.queued).toBe(false)
    expect(result.error).toMatch(/Failed to post comment to ticket/)
  })

  it('fails when needs-reengagement label fails to apply', async () => {
    const exec = vi.fn()
    exec.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      if (cmd === 'gh' && (args[0] === 'pr' || args[0] === 'issue') && args[1] === 'comment') {
        return Promise.resolve({ stdout: '' })
      }
      if (cmd === 'gh' && args[0] === 'issue' && args[1] === 'edit') {
        return Promise.reject(new Error('failed to apply label'))
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    const result = await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 42, questions: ['color'] },
      { exec }
    )

    expect(result.queued).toBe(false)
    expect(result.error).toMatch(/Failed to apply needs-reengagement label/)
  })

  it('skips ticket comment when no ticket number', async () => {
    const exec = vi.fn()
    exec.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    await queueDecisionRequest(
      { prUrl: PR_URL, questions: ['color'] },
      { exec }
    )

    const issueCalls = exec.mock.calls.filter(([, args]) => args[0] === 'issue')
    expect(issueCalls.length).toBe(0)
  })

  it('posts comment to specified ticket repo', async () => {
    const exec = vi.fn()
    exec.mockImplementation((cmd, args) => {
      if (cmd === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        return Promise.resolve({ stdout: JSON.stringify({ comments: [] }) })
      }
      return Promise.resolve({ stdout: '', stderr: '' })
    })

    await queueDecisionRequest(
      { prUrl: PR_URL, ticketNumber: 5, questions: ['color'], ticketRepo: 'G-Eskayo/clarity-captions' },
      { exec }
    )

    expect(exec).toHaveBeenCalledWith('gh', ['issue', 'comment', '5', '--repo', 'G-Eskayo/clarity-captions', '--body', expect.stringContaining('Decisions requested')])
  })
})
