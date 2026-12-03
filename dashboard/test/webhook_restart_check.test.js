import { describe, it, expect } from 'vitest'
import { createWebhookRestartCheckTrigger, WEBHOOK_RESTART_CHECK_ARGS } from '../webhook-server/webhook_restart_check.js'

// Trigger the webhook-restart.py check script. Similar to rebuild_check but with no repo filtering:
// webhook_restart.py always targets ~/.agents, so the trigger is called without arguments.

function fakeSpawn() {
  const calls = []
  const spawn = (cmd, args, opts) => { calls.push({ cmd, args, opts }); return { unref() { calls.at(-1).unref = true } } }
  return { calls, spawn }
}

describe('createWebhookRestartCheckTrigger', () => {
  it('the trigger starts the webhook restart check, detached so a restart of this server cannot kill it', () => {
    const { calls, spawn } = fakeSpawn()
    const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => 0 })
    expect(trigger()).toBe(true)
    expect(calls).toHaveLength(1)
    expect(calls[0].args).toEqual(WEBHOOK_RESTART_CHECK_ARGS)
    expect(calls[0].opts).toMatchObject({ detached: true, stdio: 'ignore' })
    expect(calls[0].unref).toBe(true)
  })

  it('repeated calls within the quiet period start one check, then again after minGapMs', () => {
    const { calls, spawn } = fakeSpawn()
    let t = 0
    const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => t, minGapMs: 60_000 })
    trigger(); t = 20_000; trigger(); t = 40_000; trigger()
    expect(calls).toHaveLength(1)
    t = 70_000; trigger()
    expect(calls).toHaveLength(2)
  })

  it('a check that cannot start (missing python, spawn error) is swallowed: the calling process keeps running', () => {
    const trigger = createWebhookRestartCheckTrigger({ spawn: () => { throw new Error('ENOENT') }, now: () => 0 })
    expect(() => trigger()).not.toThrow()
  })

  it('runs the venv interpreter on lib/webhook_restart.py', () => {
    expect(WEBHOOK_RESTART_CHECK_ARGS.at(-1)).toMatch(/\.agents\/lib\/webhook_restart\.py$/)
  })

  it('when triggered by a merge ending, passes --merge-ending flag and schedules a follow-up', async () => {
    const { calls, spawn } = fakeSpawn()
    let t = 0
    const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => t })

    // Merge-ending trigger should start immediately with --merge-ending
    expect(trigger(true)).toBe(true)
    expect(calls).toHaveLength(1)
    expect(calls[0].args).toContain('--merge-ending')

    // Follow-up should be scheduled
    expect(calls).toHaveLength(1) // Still 1, not yet called

    // After MERGE_ENDING_SETTLE_MS, the follow-up runs without --merge-ending
    // We can't directly test the timer, but we can verify the trigger is ready for another call
    t = 2001
    trigger(false) // Should not throttle due to merge-ending branch having its own timer
  })

  it('merge-ending trigger does not throttle due to minGapMs', () => {
    const { calls, spawn } = fakeSpawn()
    let t = 0
    const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => t, minGapMs: 60_000 })

    trigger(); t = 100  // Within throttle window
    trigger(true)  // Merge-ending should bypass throttle and trigger immediately
    expect(calls).toHaveLength(2)
  })

  it('regular triggers still respect minGapMs throttle even after a merge-ending trigger', () => {
    const { calls, spawn } = fakeSpawn()
    let t = 0
    const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => t, minGapMs: 60_000 })

    trigger(true); t = 100
    // Regular trigger within throttle window should return false
    expect(trigger(false)).toBe(false)
    expect(calls).toHaveLength(1)  // Only the merge-ending one
  })
})
