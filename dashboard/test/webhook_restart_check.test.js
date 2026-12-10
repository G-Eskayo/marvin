import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createWebhookRestartCheckTrigger, WEBHOOK_RESTART_CHECK_ARGS, MERGE_QUIET_MS, restartAfterRun } from '../webhook-server/webhook_restart_check.js'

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

  // #998 review: a merge's end must restart the server only once it is idle: after the post-merge jobs, with no other
  // merge or repo job running, in ONE spawn that keeps --merge-ending (no settle-window follow-up that skips it).
  describe('merge ending', () => {
    beforeEach(() => vi.useFakeTimers())
    afterEach(() => vi.useRealTimers())

    it('spawns nothing at once; one --merge-ending check after the quiet window', () => {
      const { calls, spawn } = fakeSpawn()
      const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => 0 })
      expect(trigger(true)).toBe(true)
      expect(calls).toHaveLength(0)
      vi.advanceTimersByTime(MERGE_QUIET_MS - 1)
      expect(calls).toHaveLength(0)
      vi.advanceTimersByTime(1)
      expect(calls).toHaveLength(1)
      expect(calls[0].args).toEqual([...WEBHOOK_RESTART_CHECK_ARGS, '--merge-ending'])
      vi.advanceTimersByTime(10 * MERGE_QUIET_MS)
      expect(calls).toHaveLength(1)   // no follow-up without --merge-ending
    })

    it('merges ending back to back: the window restarts, one check after the last', () => {
      const { calls, spawn } = fakeSpawn()
      const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => 0 })
      trigger(true)
      vi.advanceTimersByTime(MERGE_QUIET_MS - 100)
      trigger(true)
      vi.advanceTimersByTime(MERGE_QUIET_MS - 1)
      expect(calls).toHaveLength(0)
      vi.advanceTimersByTime(1)
      expect(calls).toHaveLength(1)
    })

    it('still busy when the window ends (a merge or repo job running): no check; the next merge end triggers again', () => {
      const { calls, spawn } = fakeSpawn()
      let busy = true
      const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => 0, busy: () => busy })
      trigger(true)
      vi.advanceTimersByTime(MERGE_QUIET_MS)
      expect(calls).toHaveLength(0)
      vi.advanceTimersByTime(10 * MERGE_QUIET_MS)
      expect(calls).toHaveLength(0)   // no polling loop
      busy = false
      trigger(true)
      vi.advanceTimersByTime(MERGE_QUIET_MS)
      expect(calls).toHaveLength(1)
    })

    it('a busy check that throws counts as busy, never a crash', () => {
      const { calls, spawn } = fakeSpawn()
      const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => 0, busy: () => { throw new Error('x') } })
      trigger(true)
      expect(() => vi.advanceTimersByTime(MERGE_QUIET_MS)).not.toThrow()
      expect(calls).toHaveLength(0)
    })

    it('a merge ending is not throttled by minGapMs, and plain triggers stay throttled', () => {
      const { calls, spawn } = fakeSpawn()
      let t = 0
      const trigger = createWebhookRestartCheckTrigger({ spawn, now: () => t, minGapMs: 60_000 })
      trigger(); t = 100
      trigger(true)
      vi.advanceTimersByTime(MERGE_QUIET_MS)
      expect(calls).toHaveLength(2)
      expect(trigger(false)).toBe(false)
    })
  })
})

// #998 review (design test 23): the merge queue's afterRun triggers the check; the trigger throwing never masks the
// after-run's own result or error.
describe('restartAfterRun', () => {
  it('runs the after-run first, then triggers a merge-ending check', async () => {
    const order = []
    const wrapped = restartAfterRun(async () => { order.push('after'); return 'ok' }, (m) => order.push(`trigger:${m}`))
    expect(await wrapped('o/r')).toBe('ok')
    expect(order).toEqual(['after', 'trigger:true'])
  })
  it('a throwing trigger does not replace the result or the error', async () => {
    const boom = () => { throw new Error('trigger broke') }
    expect(await restartAfterRun(async () => 'ok', boom)('o/r')).toBe('ok')
    await expect(restartAfterRun(async () => { throw new Error('jobs failed') }, boom)('o/r')).rejects.toThrow('jobs failed')
  })
})
