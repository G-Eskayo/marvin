import { describe, it, expect, vi, beforeEach } from 'vitest'
import { stressCheckTests } from '../webhook-server/stress_check.js'

describe('stressCheckTests', () => {
  it('returns skipped=true when no test files are found', async () => {
    const exec = vi.fn().mockResolvedValue({ stdout: '', stderr: '' })
    const result = await stressCheckTests('/tmp/scratch', { exec })
    expect(result).toMatchObject({ ok: true, skipped: true })
    expect(result.flaky).toEqual([])
  })

  it('samples test files when more than cap are found', async () => {
    const files = Array.from({ length: 15 }, (_, i) => `lib/tests/test_${i}.py`).join('\n')
    const exec = vi.fn()
      .mockResolvedValueOnce({ stdout: files, stderr: '' }) // collectTestFiles
      .mockResolvedValueOnce({ stdout: '', stderr: '' }) // CPU load
      .mockResolvedValue({ stdout: '', stderr: '' }) // test runs

    const result = await stressCheckTests('/tmp/scratch', { cap: 10, reps: 1, exec })
    expect(result.cappedEarly).toBe(true)
    expect(result.sampled.length).toBe(10)
  })

  it('reports flaky tests that fail in some reps', async () => {
    const exec = vi.fn()
      .mockResolvedValueOnce({ stdout: 'lib/tests/test_a.py\nlib/tests/test_b.py', stderr: '' }) // collectTestFiles
      .mockResolvedValueOnce({ stdout: '', stderr: '' }) // CPU load
      // test_a.py: fails once
      .mockRejectedValueOnce(new Error('failed'))
      .mockResolvedValueOnce({ stdout: '', stderr: '' })
      .mockResolvedValueOnce({ stdout: '', stderr: '' })
      // test_b.py: all pass
      .mockResolvedValueOnce({ stdout: '', stderr: '' })
      .mockResolvedValueOnce({ stdout: '', stderr: '' })
      .mockResolvedValueOnce({ stdout: '', stderr: '' })

    const result = await stressCheckTests('/tmp/scratch', { reps: 3, exec })
    expect(result.ok).toBe(false)
    expect(result.flaky).toContainEqual(expect.objectContaining({ file: 'lib/tests/test_a.py', failed: 1, total: 3 }))
  })

  it('stops early when wall clock time is exceeded', async () => {
    const exec = vi.fn()
      .mockResolvedValueOnce({ stdout: 'lib/tests/test_a.py\nlib/tests/test_b.py\nlib/tests/test_c.py', stderr: '' })
      .mockResolvedValueOnce({ stdout: '', stderr: '' }) // CPU load
      .mockImplementationOnce(async () => {
        // Simulate slow test
        await new Promise(r => setTimeout(r, 150))
        return { stdout: '', stderr: '' }
      })

    const result = await stressCheckTests('/tmp/scratch', { wallClockMs: 100, reps: 3, exec })
    // Should have stopped early due to time limit
    expect(result.cappedEarly).toBe(true)
  })

  it('returns skipped when no changes found in diff', async () => {
    const exec = vi.fn()
      .mockRejectedValueOnce(new Error('no diff')) // git diff fails
      .mockRejectedValueOnce(new Error('no find')) // find fails

    const result = await stressCheckTests('/tmp/scratch', { exec })
    expect(result.skipped).toBe(true)
  })
})
