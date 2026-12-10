// dashboard/test/support/wait_until.test.js: vitest-side tests for the shared waitUntil helper.
// Tests 1-4 (Python equivalent to lib/tests/test_wait_until.py).

import { describe, it, expect, vi } from 'vitest'
import { waitUntil } from './wait_until.js'

describe('waitUntil', () => {
  it('returns true as soon as cond turns true, well before timeout elapses', async () => {
    const start = Date.now()
    const result = await waitUntil(() => Promise.resolve(true), { timeout: 10000, interval: 50 })
    const elapsed = Date.now() - start
    expect(result).toBe(true)
    expect(elapsed).toBeLessThan(100) // Returns immediately, not after full timeout
  })

  it('returns false (never throws) when cond never turns true within timeout', async () => {
    const start = Date.now()
    const result = await waitUntil(() => Promise.resolve(false), { timeout: 100, interval: 50 })
    const elapsed = Date.now() - start
    expect(result).toBe(false)
    expect(elapsed).toBeGreaterThanOrEqual(90) // Waited roughly the full timeout
    expect(elapsed).toBeLessThan(200)
  })

  it('interval controls poll frequency', async () => {
    let callCount = 0
    const counter = async () => {
      callCount++
      return false
    }
    // With timeout=1000 and interval=100, expect roughly 10 calls (±5 for variance)
    await waitUntil(counter, { timeout: 1000, interval: 100 })
    expect(callCount).toBeGreaterThan(5)
    expect(callCount).toBeLessThan(20)
  })

  it('cond exception propagates immediately instead of being swallowed', async () => {
    const badCond = () => Promise.reject(new Error('condition broke'))
    await expect(waitUntil(badCond, { timeout: 5000 })).rejects.toThrow('condition broke')
  })
})
