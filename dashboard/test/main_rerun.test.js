import { describe, it, expect } from 'vitest'
import { fetchMainRunStatus, shouldRequestRerun, requestRerun } from '../webhook-server/main_rerun.js'

describe('main_rerun', () => {
  it('fetchMainRunStatus returns run status from GitHub', async () => {
    const exec = async (cmd, args) => {
      if (args.includes('commits')) {
        return { stdout: JSON.stringify({ run_id: '123', status: 'completed', attempt: 1 }) }
      }
      throw new Error('unexpected call')
    }
    const run = await fetchMainRunStatus(exec, 'o/m', 'abc123')
    expect(run.run_id).toBe('123')
    expect(run.status).toBe('completed')
  })

  it('shouldRequestRerun is true for completed attempt 1 with failure', () => {
    const run = { status: 'completed', attempt: 1, conclusion: 'failure', run_id: '123' }
    expect(shouldRequestRerun(run)).toBe(true)
  })

  it('shouldRequestRerun is false for completed attempt 2', () => {
    const run = { status: 'completed', attempt: 2, conclusion: 'success', run_id: '123' }
    expect(shouldRequestRerun(run)).toBe(false)
  })

  it('shouldRequestRerun is false for pending attempt 1', () => {
    const run = { status: 'in_progress', attempt: 1, run_id: '123' }
    expect(shouldRequestRerun(run)).toBe(false)
  })

  it('requestRerun calls gh run rerun', async () => {
    let called = false
    const exec = async (cmd, args) => {
      if (cmd === 'gh' && args[0] === 'run' && args[1] === 'rerun') {
        called = true
        return { stdout: 'rerun requested' }
      }
      throw new Error('unexpected call')
    }
    await requestRerun(exec, 'o/m', '123')
    expect(called).toBe(true)
  })

  it('requestRerun throws without run ID', async () => {
    const exec = async () => { throw new Error('should not call') }
    await expect(requestRerun(exec, 'o/m', null)).rejects.toThrow('run ID unknown')
  })
})
