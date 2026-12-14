import { describe, it, expect, beforeEach, vi } from 'vitest'
import { getSealBetaView, setSealBetaOverride, clearSealBetaCache } from '../electron/main/seal_beta.js'

// Mock execution of the Python CLI
function mockExecFile(result, delay = 0) {
  return async () => {
    if (delay) await new Promise(r => setTimeout(r, delay))
    return JSON.stringify(result)
  }
}

describe('seal_beta.js', () => {
  beforeEach(() => {
    clearSealBetaCache()
  })

  describe('getSealBetaView', () => {
    it('parses and returns a valid dashboard JSON', async () => {
      const mockDash = {
        summary: { totals: { conversations: 10 } },
        status: { ok: true },
        amber: { lag_p95: 1.5 },
        override: null
      }
      const result = await getSealBetaView({ run: mockExecFile(mockDash) })
      expect(result.view).toEqual(mockDash)
      expect(result.error).toBeNull()
    })

    it('caches results within TTL', async () => {
      const mockDash = { summary: {}, status: { ok: true }, amber: {}, override: null }
      let callCount = 0
      const run = async () => {
        callCount++
        return JSON.stringify(mockDash)
      }
      const now = Date.now()
      const result1 = await getSealBetaView({ run, now })
      const result2 = await getSealBetaView({ run, now: now + 30_000 })
      expect(callCount).toBe(1)
      expect(result1.view).toEqual(result2.view)
    })

    it('refreshes after TTL expires', async () => {
      const mockDash = { summary: {}, status: { ok: true }, amber: {}, override: null }
      let callCount = 0
      const run = async () => {
        callCount++
        return JSON.stringify(mockDash)
      }
      const now = Date.now()
      await getSealBetaView({ run, now })
      await getSealBetaView({ run, now: now + 70_000 }) // After 60s TTL
      expect(callCount).toBe(2)
    })

    it('handles JSON parse errors gracefully', async () => {
      const run = async () => 'not valid json'
      const result = await getSealBetaView({ run })
      expect(result.error).toBeTruthy()
      expect(result.view).toBeNull()
    })

    it('handles missing dashboard structure', async () => {
      const run = async () => JSON.stringify({ invalid: 'structure' })
      const result = await getSealBetaView({ run })
      expect(result.error).toBeTruthy()
    })

    it('shares inflight requests', async () => {
      const mockDash = { summary: {}, status: { ok: true }, amber: {}, override: null }
      let callCount = 0
      const run = async () => {
        callCount++
        return JSON.stringify(mockDash)
      }
      const promise1 = getSealBetaView({ run })
      const promise2 = getSealBetaView({ run })
      const [result1, result2] = await Promise.all([promise1, promise2])
      expect(callCount).toBe(1)
      expect(result1).toEqual(result2)
    })
  })

  describe('setSealBetaOverride', () => {
    it('calls the set-override command with numeric hours', async () => {
      const run = async () => JSON.stringify({ ok: true })
      const result = await setSealBetaOverride(12, { run })
      expect(result.ok).toBe(true)
    })

    it('calls the set-override command with null to clear', async () => {
      const run = async () => JSON.stringify({ ok: true })
      const result = await setSealBetaOverride(null, { run })
      expect(result.ok).toBe(true)
    })

    it('validates numeric hours', async () => {
      const run = async () => JSON.stringify({ ok: true })
      const result = await setSealBetaOverride('invalid', { run })
      expect(result.ok).toBe(false)
      expect(result.error).toBeTruthy()
    })

    it('clears the cache after a successful set', async () => {
      const mockDash = { summary: {}, status: { ok: true }, amber: {}, override: 12 }
      let callCount = 0
      const run = async () => {
        callCount++
        return JSON.stringify(mockDash)
      }
      await getSealBetaView({ run })
      expect(callCount).toBe(1)
      await setSealBetaOverride(24, { run: async () => JSON.stringify({ ok: true }) })
      await getSealBetaView({ run })
      expect(callCount).toBe(2) // Cache was cleared
    })
  })
})
