/* Tests for dashboard/webhook-server/auto_merge_revert.js (marvin#1123).
 *
 * npm test -- test/revert.test.js
 */
import { describe, it, expect } from 'vitest'
import { revertImpact, revertPr, handleRevertRequest } from '../webhook-server/auto_merge_revert.js'

describe('revertImpact', () => {
  it('rejects non-GitHub PR URL at the HTTP layer', async () => {
    await expect(async () => {
      await revertImpact('https://example.com/something', {
        exec: async (python, args) => {
          throw new Error('should not exec')
        }
      })
    }).rejects.toThrow(/Not a GitHub PR URL/)
  })
})

describe('revertPr', () => {
  it('rejects non-GitHub PR URL at the HTTP layer', async () => {
    await expect(async () => {
      await revertPr('not-a-url', '', {
        exec: async (python, args) => {
          throw new Error('should not exec')
        }
      })
    }).rejects.toThrow(/Not a GitHub PR URL/)
  })
})

describe('handleRevertRequest', () => {
  it('impact action surfaces file overlap', async () => {
    const fakeExec = async () => {
      return { stdout: JSON.stringify({ dependents: [2, 3] }) }
    }
    const result = await handleRevertRequest(
      { action: 'impact', prUrl: 'https://github.com/G-Eskayo/marvin/pull/1' },
      fakeExec
    )
    expect(result.status).toBe(200)
    expect(result.body).toHaveProperty('dependents')
  })

  it('revert action returns success', async () => {
    const fakeExec = async (python, args) => {
      if (args[0] === 'revert') {
        return { stdout: JSON.stringify({ success: true, url: 'https://github.com/G-Eskayo/marvin/pull/999' }) }
      }
      throw new Error('unexpected')
    }
    const result = await handleRevertRequest(
      { action: 'revert', prUrl: 'https://github.com/G-Eskayo/marvin/pull/1', reason: 'test' },
      fakeExec
    )
    expect(result.status).toBe(200)
    expect(result.body.success).toBe(true)
  })

  it('revert action returns failure on error', async () => {
    const fakeExec = async (python, args) => {
      if (args[0] === 'revert') {
        return { stdout: JSON.stringify({ success: false, message: 'not found' }) }
      }
      throw new Error('unexpected')
    }
    const result = await handleRevertRequest(
      { action: 'revert', prUrl: 'https://github.com/G-Eskayo/marvin/pull/1' },
      fakeExec
    )
    expect(result.status).toBe(400)
    expect(result.body.success).toBe(false)
  })

  it('rejects unknown action', async () => {
    const result = await handleRevertRequest(
      { action: 'unknown', prUrl: 'https://github.com/G-Eskayo/marvin/pull/1' },
      async () => {}
    )
    expect(result.status).toBe(400)
    expect(result.body.error).toMatch(/Unknown revert action/)
  })
})
