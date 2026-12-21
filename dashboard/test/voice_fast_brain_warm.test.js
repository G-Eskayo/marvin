import { describe, it, expect } from 'vitest'
import { warmFastBrainWithRetry } from '../mobile-backend/fast_brain.js'

function rig(results) {
  const waits = []
  let calls = 0
  return { waits, calls: () => calls, warm: async () => results[calls++] ?? false, sleep: async (ms) => { waits.push(ms) } }
}

describe('warmFastBrainWithRetry', () => {
  it('warms once and stops when Ollama is already up', async () => {
    const r = rig([true])
    expect(await warmFastBrainWithRetry(r)).toBe(true)
    expect([r.calls(), r.waits]).toEqual([1, []])
  })

  it('keeps trying until Ollama comes up after a restart', async () => {
    const r = rig([false, false, true])
    expect(await warmFastBrainWithRetry(r)).toBe(true)
    expect([r.calls(), r.waits]).toEqual([3, [5000, 10000]])
  })

  it('waits at most a minute between tries, and gives up in the end', async () => {
    const r = rig([])
    expect(await warmFastBrainWithRetry({ ...r, attempts: 7 })).toBe(false)
    expect([r.calls(), r.waits]).toEqual([7, [5000, 10000, 20000, 40000, 60000, 60000]])
  })
})
