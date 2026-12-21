// The Claude kept open for voice (marvin#1825): one turn at a time, no words leaking between turns, and out of the
// way when it breaks.
import { describe, it, expect, afterEach, vi } from 'vitest'
import { EventEmitter } from 'events'
import { PassThrough } from 'stream'
import { createWarmSession } from '../mobile-backend/voice_session.js'
import { READ_ONLY_TOOLS } from '../mobile-backend/session_runner.js'

const made = []
function fakeSpawn(bin, args, opts) {
  const c = new EventEmitter()
  Object.assign(c, { args, opts, stdout: new PassThrough(), stdin: new PassThrough(), asked: [], killed: false })
  c.kill = () => { c.killed = true }
  c.stdin.on('data', (d) => c.asked.push(...String(d).trim().split('\n').map((l) => JSON.parse(l).message.content)))
  c.out = (...evts) => evts.forEach((e) => c.stdout.write(JSON.stringify(e) + '\n'))
  c.word = (text) => c.out({ type: 'stream_event', event: { delta: { type: 'text_delta', text } } })
  c.done = (text, id = 's1', extra = {}) => c.out(
    { type: 'assistant', message: { content: [{ type: 'text', text }] } }, { type: 'result', result: text, session_id: id, ...extra })
  made.push(c)
  return c
}
const last = () => made.at(-1)
const until = (fn) => vi.waitFor(() => { if (!fn()) throw new Error('not yet') })
let warm
const start = (id = null, opts = {}) => { warm = createWarmSession({ spawnFn: fakeSpawn, log: () => {}, retryMs: [0], ...opts }); warm.open(id); return warm }
const opened = async (id = null, opts) => { start(id, opts); last().done('Ready.', id || 's1'); await until(() => warm.ready(id)); return warm }
const collect = async (gen) => { const out = []; for await (const e of gen) out.push(e); return out }
afterEach(() => { warm?.close(); made.length = 0 })

describe('the open voice session', () => {
  it('has the read tools and nothing else, and picks up the Thread', async () => {
    await opened('t1')
    const a = last().args
    expect(a[a.indexOf('--tools') + 1]).toBe(READ_ONLY_TOOLS.join(','))
    expect(a[a.indexOf('--allowedTools') + 1]).toBe(READ_ONLY_TOOLS.join(','))
    expect(a).toEqual(expect.arrayContaining(['--strict-mcp-config', 'dontAsk', '--resume', 't1']))
    expect(last().opts.env.MARVIN_LAUNCH_KIND).toBe('interactive')
  })

  it('is not ready until it has opened, nor for another session', async () => {
    start('t1')
    expect(warm.ready('t1')).toBe(false)
    last().done('Ready.', 't1')
    await until(() => warm.ready('t1'))
    expect(warm.ready('t2')).toBe(false)
    expect(warm.ready(null)).toBe(false)
  })

  it('gives words as they are written, once, and stays open for the next turn', async () => {
    await opened()
    for (const [q, id] of [['one', 's1'], ['two', 's1']]) {
      const turn = collect(warm.run({ message: q }))
      await until(() => last().asked.at(-1) === q)
      expect(warm.ready('s1') || warm.ready(null)).toBe(false) // one at a time
      last().word('Hel'); last().word('lo.'); last().done('Hello.', id)
      expect((await turn).filter((e) => e.type === 'text').map((e) => e.text)).toEqual(['Hel', 'lo.'])
      expect(warm.ready('s1')).toBe(true)
    }
    expect(made).toHaveLength(1)
  })

  it('refuses a second turn while one is running', async () => {
    await opened()
    const first = collect(warm.run({ message: 'a' }))
    await expect(collect(warm.run({ message: 'b' }))).rejects.toThrow(/not free/)
    await until(() => last().asked.at(-1) === 'a')
    last().done('A.')
    await first
  })

  it('a crash mid-turn is an error, and another is opened on the same Thread', async () => {
    await opened('t1')
    const turn = collect(warm.run({ message: 'a' }))
    last().emit('exit', 1)
    await expect(turn).rejects.toThrow(/ended/)
    await until(() => made.length === 2)
    expect(last().args.slice(-2)).toEqual(['--resume', 't1'])
  })

  it('an abandoned turn closes it, so its late words never reach the next question', async () => {
    await opened()
    const turn = warm.run({ message: 'a' })
    const next = turn.next()
    await until(() => last().asked.at(-1) === 'a')
    last().word('Hi')
    await next
    await turn.return()
    expect(made[0].killed).toBe(true)
    await until(() => made.length === 2)
  })

  it('a turn that hangs is ended', async () => {
    await opened(null, { turnTimeoutMs: 20 })
    await expect(collect(warm.run({ message: 'a' }))).rejects.toThrow(/ended/)
    expect(made[0].killed).toBe(true)
  })

  it('follows the Thread to another session, and leaves alone the one it is in', async () => {
    await opened('t1')
    warm.follow('t1')
    expect(made).toHaveLength(1)
    warm.follow('t2')
    expect(made).toHaveLength(2)
    expect(last().args.slice(-2)).toEqual(['--resume', 't2'])
    made[0].emit('exit', 0) // the old one's exit must not disturb the new one
    last().done('Ready.', 't2')
    await until(() => warm.ready('t2'))
    expect(made).toHaveLength(2)
  })

  it('is replaced after enough turns, on the same Thread', async () => {
    await opened(null, { maxTurns: 1 })
    const turn = collect(warm.run({ message: 'a' }))
    await until(() => last().asked.at(-1) === 'a')
    last().done('A.', 's7')
    await turn
    expect(made).toHaveLength(2)
    expect(last().args.slice(-2)).toEqual(['--resume', 's7'])
  })

  it('failing to open waits longer each time, and closing stops it for good', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      start(null, { retryMs: [10, 1000] })
      last().emit('exit', 1)
      vi.advanceTimersByTime(10)
      expect(made).toHaveLength(2)
      last().emit('error', new Error('ENOENT'))
      vi.advanceTimersByTime(999)
      expect(made).toHaveLength(2)
      vi.advanceTimersByTime(1)
      expect(made).toHaveLength(3)
      last().emit('exit', 1)
      warm.close()
      vi.advanceTimersByTime(1e6)
      expect(made).toHaveLength(3)
    } finally {
      vi.useRealTimers()
    }
  })
})
