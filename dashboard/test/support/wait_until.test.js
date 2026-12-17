/**
 * Test the shared waitUntil helper.
 */
import { describe, it, expect, vi } from 'vitest'
import { waitUntil } from './wait_until.js'

describe('waitUntil', () => {
  it('Test #20a: Returns true as soon as condition becomes truthy', async () => {
    const start = Date.now()
    const result = await waitUntil(() => true, { timeout: 5000 })
    const elapsed = Date.now() - start
    expect(result).toBe(true)
    expect(elapsed).toBeLessThan(100)
  })

  it('Test #20b: Returns false after timeout when condition never becomes true', async () => {
    const start = Date.now()
    const result = await waitUntil(() => false, { timeout: 100, interval: 20 })
    const elapsed = Date.now() - start
    expect(result).toBe(false)
    expect(elapsed).toBeGreaterThanOrEqual(80)
    expect(elapsed).toBeLessThan(200)
  })

  it('Test #20c: Propagates exceptions from predicate', async () => {
    const thrower = () => { throw new Error('test error') }
    await expect(waitUntil(thrower, { timeout: 1000 })).rejects.toThrow('test error')
  })

  it('Test #20d: timeout=0 checks once and returns immediately', async () => {
    let checkCount = 0
    const result = await waitUntil(() => {
      checkCount++
      return false
    }, { timeout: 0, interval: 50 })
    expect(result).toBe(false)
    expect(checkCount).toBe(1)
  })

  it('Test #20e: Eventually succeeds when condition becomes true on later checks', async () => {
    let checkCount = 0
    const result = await waitUntil(() => {
      checkCount++
      return checkCount > 2  // True on 3rd call
    }, { timeout: 5000, interval: 10 })
    expect(result).toBe(true)
    expect(checkCount).toBeGreaterThanOrEqual(3)
  })
})
