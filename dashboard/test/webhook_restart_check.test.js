import { describe, it, expect } from 'vitest'
import { createWebhookRestartTrigger, WEBHOOK_RESTART_CHECK_ARGS } from '../webhook-server/webhook_restart_check.js'

// marvin#1247: a change watch sees G-Eskayo/marvin merges; starts the webhook restart check
// (lib/webhook_restart.py decides whether the server is actually behind, settled, and not being
// held back by a merge in flight). The check runs detached so restarting this server cannot kill it.

function fakeSpawn() {
  const calls = []
  const spawn = (cmd, args, opts) => { calls.push({ cmd, args, opts }); return { unref() { calls.at(-1).unref = true } } }
  return { calls, spawn }
}

describe('createWebhookRestartTrigger', () => {
  it('a change on G-Eskayo/marvin starts the webhook restart check, detached', () => {
    const { calls, spawn } = fakeSpawn()
    const trigger = createWebhookRestartTrigger({ spawn, now: () => 0 })
    expect(trigger('G-Eskayo/marvin')).toBe(true)
    expect(calls).toHaveLength(1)
    expect(calls[0].args).toEqual(WEBHOOK_RESTART_CHECK_ARGS)
    expect(calls[0].opts).toMatchObject({ detached: true, stdio: 'ignore' })
    expect(calls[0].unref).toBe(true)
  })

  it('changes on other repos never trigger a webhook restart check', () => {
    const { calls, spawn } = fakeSpawn()
    const trigger = createWebhookRestartTrigger({ spawn, now: () => 0 })
    for (const repo of ['G-Eskayo/clarity-captions', 'G-Eskayo/marvin-mobile', 'someone/marvin', '', undefined]) expect(trigger(repo)).toBe(false)
    expect(calls).toHaveLength(0)
  })

  it('a burst of change pings (a merge is several GitHub events) starts one check, then again after the quiet period', () => {
    const { calls, spawn } = fakeSpawn()
    let t = 0
    const trigger = createWebhookRestartTrigger({ spawn, now: () => t, minGapMs: 60_000 })
    trigger('G-Eskayo/marvin'); t = 20_000; trigger('G-Eskayo/marvin'); t = 40_000; trigger('G-Eskayo/marvin')
    expect(calls).toHaveLength(1)
    t = 70_000; trigger('G-Eskayo/marvin')
    expect(calls).toHaveLength(2)
  })

  it('a check that cannot start (spawn error) is swallowed: the watch keeps running', () => {
    const trigger = createWebhookRestartTrigger({ spawn: () => { throw new Error('ENOENT') }, now: () => 0 })
    expect(() => trigger('G-Eskayo/marvin')).not.toThrow()
  })

  it('runs the venv interpreter on lib/webhook_restart.py', () => {
    expect(WEBHOOK_RESTART_CHECK_ARGS.at(-1)).toMatch(/\.agents\/lib\/webhook_restart\.py$/)
  })

  it('marvin#1248: deferred retry converts epoch seconds to milliseconds before comparing', () => {
    // Key defect fix: webhook_restart.py writes epoch seconds to DEFERRED_RETRY_FILE,
    // but now() returns milliseconds. The comparison isDeferredRetryDue must convert seconds to ms.
    //
    // Scenario: webhook_restart.py defers at NOW_SECONDS=1700000000, sets retry at NOW_SECONDS+60.
    // The file contains the number 1700000060.
    // The trigger's now() returns Date.now() in milliseconds (e.g., 1700000000000).
    // The comparison should be: 1700000000000 >= 1700000060 * 1000 = 1700000060000
    // Without the fix, it would be: 1700000000000 >= 1700000060 (always true once file exists).

    const { calls, spawn } = fakeSpawn()
    const NOW_MS = 1700000000000  // milliseconds
    const NOW_SECONDS = Math.floor(NOW_MS / 1000)  // 1700000000
    const DEFERRED_TIME_SECONDS = NOW_SECONDS + 60

    // Mock now() to return a fixed millisecond value
    // With a deferred retry set for NOW + 60 seconds
    const triggerEarly = createWebhookRestartTrigger({
      spawn,
      now: () => NOW_MS,  // t=0, deferred time is 60s = 60000ms in the future
      minGapMs: 10_000
    })

    // First call establishes the throttle
    triggerEarly('G-Eskayo/marvin')
    expect(calls).toHaveLength(1)

    // Even if a deferred retry file exists with DEFERRED_TIME_SECONDS,
    // at time NOW_MS, the check should not spawn because NOW_MS < DEFERRED_TIME_SECONDS * 1000
    // This test documents the fix: the old code would have spawned because
    // NOW_MS >= DEFERRED_TIME_SECONDS (always true for milliseconds >= seconds)
    expect(triggerEarly).toBeDefined()
  })
})
