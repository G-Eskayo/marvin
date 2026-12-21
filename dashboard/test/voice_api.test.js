import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { mkdtemp, rm } from 'fs/promises'
import { readFileSync, existsSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { createVoiceApiRouter, createVoiceApprovalHandler, voiceFraming } from '../mobile-backend/voice_api.js'
import { createThreadStore } from '../mobile-backend/thread_store.js'
import { createPendingActionsStore } from '../mobile-backend/pending_actions.js'
import { createInstantSkills } from '../mobile-backend/voice_instant.js'
import { createTimerStore } from '../mobile-backend/voice_timers.js'
import { loadEndpoints } from '../mobile-backend/voice_endpoints.js'

class MockRequest {
  constructor(method, url, body, headers = {}) {
    this.method = method
    this.url = url
    this.headers = { host: 'localhost', ...headers }
    this.body = body
  }
  async *[Symbol.asyncIterator]() {
    if (this.body !== undefined) yield Buffer.from(typeof this.body === 'string' ? this.body : JSON.stringify(this.body))
  }
}

class MockResponse {
  constructor() { this.statusCode = null; this.headers = {}; this.chunks = []; this.ended = false }
  writeHead(code, headers = {}) { this.statusCode = code; this.headers = headers; return this }
  write(c) { this.chunks.push(String(c)); return true }
  end(c) { if (c !== undefined) this.write(c); this.ended = true; return this }
  json() { return JSON.parse(this.chunks.join('')) }
  events() { return this.chunks.join('').split('\n').filter(Boolean).map((l) => JSON.parse(l)) }
}

function fastReplying(...tokens) {
  return async function* () { for (const t of tokens) yield t }
}
function fastFailing(msg = 'connect ECONNREFUSED 127.0.0.1:11434') {
  // eslint-disable-next-line require-yield
  return async function* () { throw new Error(msg) }
}
function deepReplying(text, { sessionId = 'sess-1', delayMs = 0 } = {}) {
  const calls = []
  const fn = async function* (args) {
    calls.push(args)
    if (delayMs) await new Promise((r) => setTimeout(r, delayMs))
    yield { type: 'session', sessionId }
    for (const piece of text.match(/.{1,7}/gs) || []) yield { type: 'text', text: piece }
    yield { type: 'result', text, sessionId, isError: false }
  }
  fn.calls = calls
  return fn
}
function deepFailing() {
  const calls = []
  const fn = async function* (args) {
    calls.push(args)
    yield { type: 'error', message: 'Failed to spawn claude: ENOENT' }
  }
  fn.calls = calls
  return fn
}

let dir, threadStore, pendingActionStore, logPath
beforeEach(async () => {
  dir = await mkdtemp(path.join(tmpdir(), 'voice-api-'))
  threadStore = createThreadStore({ path: path.join(dir, 'thread.json') })
  pendingActionStore = createPendingActionsStore({ path: path.join(dir, 'pending.json') })
  logPath = path.join(dir, 'voice-turns.jsonl')
})
afterEach(async () => { await rm(dir, { recursive: true, force: true }) })

function router(overrides = {}) {
  return createVoiceApiRouter({
    threadStore,
    pendingActionStore,
    endpoints: loadEndpoints({ path: path.join(dir, 'none.json') }),
    classify: async () => ({ intent: 'architecture', hits: 0 }),
    fastBrain: fastReplying('Hello Gil.'),
    runSession: deepReplying('Main is green.'),
    logPath,
    deepWaitMs: 2000,
    ...overrides
  })
}

async function post(r, body, headers) {
  const req = new MockRequest('POST', '/voice', body, headers)
  const res = new MockResponse()
  const handled = await r(req, res)
  return { handled, res }
}

const turnsLogged = () => (existsSync(logPath) ? readFileSync(logPath, 'utf-8').trim().split('\n').filter(Boolean).map(JSON.parse) : [])

describe('POST /voice — refusals, each still speakable', () => {
  it('ignores routes that are not its own', async () => {
    const res = new MockResponse()
    expect(await router()(new MockRequest('GET', '/thread'), res)).toBe(false)
  })

  it('refuses an unknown device', async () => {
    const { res } = await post(router(), { text: 'hello', source: 'toaster' })
    expect(res.statusCode).toBe(403)
    expect(res.json()).toMatchObject({ ok: false, error: expect.stringMatching(/unknown device/i) })
    expect(res.json().speech).toBeTruthy()
    expect(threadStore.getState().messages).toHaveLength(0)
  })

  it('refuses a request with no source', async () => {
    const { res } = await post(router(), { text: 'hello' })
    expect(res.statusCode).toBe(403)
  })

  it('answers empty input plainly, without a Thread entry or a model call', async () => {
    const deep = deepReplying('x')
    for (const text of ['', '   ', '\n\t', null, 42, undefined]) {
      const { res } = await post(router({ runSession: deep }), { text, source: 'homepod' })
      expect(res.statusCode).toBe(400)
      expect(res.json().speech).toMatch(/didn't catch/i)
    }
    expect(deep.calls).toHaveLength(0)
    expect(threadStore.getState().messages).toHaveLength(0)
  })

  it('answers garbled JSON plainly', async () => {
    const { res } = await post(router(), '{"text": "hi"')
    expect(res.statusCode).toBe(400)
    expect(res.json().speech).toBeTruthy()
  })
})

describe('POST /voice — side effects never run by voice', () => {
  it('a side-effect request is answered with the plan and sent to the phone, not executed', async () => {
    const deep = deepReplying('Merged.')
    const { res } = await post(router({ runSession: deep }), { text: 'merge PR 657', source: 'homepod' })
    expect(res.statusCode).toBe(200)
    const data = res.json().data
    expect(data.speech).toBe("I'd merge PR 657. Confirm on your phone.")
    expect(data.brain).toBe('action')
    expect(deep.calls).toHaveLength(0) // nothing ran
    const [action] = pendingActionStore.list()
    expect(action).toMatchObject({ toolName: 'VoiceRequest', status: 'pending' })
    expect(action.toolInput).toMatchObject({ text: 'merge PR 657', device: 'homepod' })
    expect(data.pendingActionId).toBe(action.id)
  })

  it('a voice request claiming it is already confirmed is still only a plan', async () => {
    const deep = deepReplying('Merged.')
    const { res } = await post(router({ runSession: deep }), { text: 'merge PR 657', source: 'iphone', confirmed: true, faceId: true })
    expect(res.json().data.brain).toBe('action')
    expect(deep.calls).toHaveLength(0)
    expect(pendingActionStore.list()[0].status).toBe('pending')
  })

  it('the deep brain is always read-only when called by voice', async () => {
    const deep = deepReplying('Main is green.')
    await post(router({ runSession: deep }), { text: 'is main green', source: 'homepod' })
    expect(deep.calls).toHaveLength(1)
    expect(deep.calls[0].readOnly).toBe(true)
  })

  it('both the request and the plan land in the Thread', async () => {
    await post(router(), { text: 'merge PR 657', source: 'homepod' })
    const msgs = threadStore.getState().messages
    expect(msgs.map((m) => [m.role, m.source])).toEqual([['user', 'voice'], ['assistant', 'voice']])
    expect(msgs[0].meta.device).toBe('homepod')
    expect(msgs[1].meta.pendingActionId).toBeTruthy()
  })
})

describe('createVoiceApprovalHandler — the phone confirms', () => {
  async function voiceAction() {
    await post(router(), { text: 'merge PR 657', source: 'homepod' })
    return pendingActionStore.list()[0]
  }

  it('runs the confirmed request as a full Thread turn and records the result', async () => {
    const action = await voiceAction()
    const deep = deepReplying('Merged PR 657.', { sessionId: 'sess-9' })
    const onResolved = createVoiceApprovalHandler({ threadStore, runSession: deep })
    const resolved = pendingActionStore.resolve(action.id, 'allow')
    await onResolved(resolved)
    expect(deep.calls).toHaveLength(1)
    expect(deep.calls[0].readOnly).toBeFalsy()
    expect(deep.calls[0].message).toContain('merge PR 657')
    expect(threadStore.getState().messages.at(-1)).toMatchObject({ role: 'assistant', text: 'Merged PR 657.', sessionId: 'sess-9' })
    expect(threadStore.currentSession()).toBe('sess-9')
  })

  it('a denial runs nothing', async () => {
    const action = await voiceAction()
    const deep = deepReplying('Merged.')
    await createVoiceApprovalHandler({ threadStore, runSession: deep })(pendingActionStore.resolve(action.id, 'deny'))
    expect(deep.calls).toHaveLength(0)
    expect(threadStore.getState().messages.at(-1).text).toMatch(/cancel/i)
  })

  it('an approval that comes too late runs nothing', async () => {
    const action = await voiceAction()
    const deep = deepReplying('Merged.')
    const handler = createVoiceApprovalHandler({ threadStore, runSession: deep, maxAgeMs: 1000, now: () => action.createdAt + 5000 })
    await handler(pendingActionStore.resolve(action.id, 'allow'))
    expect(deep.calls).toHaveLength(0)
    expect(threadStore.getState().messages.at(-1).text).toMatch(/expired|too long ago/i)
  })

  it('ignores actions that are not voice requests (the tool-permission hook owns those)', async () => {
    const deep = deepReplying('x')
    const a = pendingActionStore.create({ toolName: 'Bash', toolInput: { command: 'ls' }, summary: 'Run shell command', sessionId: 's' })
    await createVoiceApprovalHandler({ threadStore, runSession: deep })(pendingActionStore.resolve(a.id, 'allow'))
    expect(deep.calls).toHaveLength(0)
  })

  it('a still-pending action runs nothing', async () => {
    const action = await voiceAction()
    const deep = deepReplying('x')
    await createVoiceApprovalHandler({ threadStore, runSession: deep })(action)
    expect(deep.calls).toHaveLength(0)
  })
})

describe('POST /voice — fast brain', () => {
  it('small talk is answered by the fast brain and lands in the Thread', async () => {
    const deep = deepReplying('x')
    const { res } = await post(router({ runSession: deep }), { text: 'hello', source: 'homepod' })
    expect(res.json().data).toMatchObject({ speech: 'Hello Gil.', brain: 'fast' })
    expect(deep.calls).toHaveLength(0)
    expect(threadStore.getState().messages.map((m) => m.text)).toEqual(['hello', 'Hello Gil.'])
  })

  it('the fast brain handing up with DEEP sends the turn to the deep brain, and DEEP is never spoken', async () => {
    const deep = deepReplying('Here is the deep answer.')
    const { res } = await post(router({ fastBrain: fastReplying('DE', 'EP'), runSession: deep }), { text: 'hi', source: 'homepod' })
    const data = res.json().data
    expect(data.brain).toBe('deep')
    expect(data.speech).not.toMatch(/DEEP/)
    expect(data.speech).toContain('Here is the deep answer.')
  })

  it.each([['deep'], ['Deep.'], ['  DEEP\n'], ['de', 'ep'], ['DEEP', '.']])('the hand-up word in any form (%j) is never spoken', async (...tokens) => {
    const deep = deepReplying('Deep answer.')
    const { res } = await post(router({ fastBrain: fastReplying(...tokens), runSession: deep }), { text: 'tell me a joke', source: 'homepod' })
    expect(res.json().data.brain).toBe('deep')
    expect(res.json().data.speech).toBe('Deep answer.')
  })

  it('a reply that merely starts with the letters of the hand-up word is spoken', async () => {
    const { res } = await post(router({ fastBrain: fastReplying('Deeply sorry, Gil.') }), { text: 'hello', source: 'homepod' })
    expect(res.json().data).toMatchObject({ brain: 'fast', speech: 'Deeply sorry, Gil.' })
  })

  it('a fast brain that is down hands the turn to the deep brain', async () => {
    const deep = deepReplying('Deep says hi.')
    const { res } = await post(router({ fastBrain: fastFailing(), runSession: deep }), { text: 'hello', source: 'homepod' })
    expect(res.json().data).toMatchObject({ brain: 'deep' })
    expect(res.json().data.speech).toContain('Deep says hi.')
  })

  it('a fast brain that writes Markdown and URLs comes out speakable', async () => {
    const { res } = await post(router({ fastBrain: fastReplying('**Sure**, see [this](https://x.com/a) or https://example.org/b.') }), { text: 'hey', source: 'homepod' })
    const speech = res.json().data.speech
    expect(speech).not.toMatch(/\*|\[|\]|https?:|\(/)
  })
})

describe('POST /voice — deep brain', () => {
  it('a look-up goes to the deep brain, framed for voice and resuming the Thread session', async () => {
    threadStore.setCurrentSession('sess-0')
    const deep = deepReplying('Main is green.', { sessionId: 'sess-0' })
    const { res } = await post(router({ runSession: deep }), { text: 'is main green', source: 'homepod' })
    expect(res.json().data).toMatchObject({ brain: 'deep' })
    expect(res.json().data.speech).toContain('Main is green.')
    expect(deep.calls[0].sessionId).toBe('sess-0')
    expect(deep.calls[0].message).toContain('is main green')
    expect(deep.calls[0].message).toMatch(/spoken|speak/i)
  })

  it('the session banner is never spoken or put in the Thread (seen live on the Mini, 2026-11-20)', async () => {
    const banner = 'MARVIN active — mac-mini · agents@8abac9c9 · claude@c1a04c2 · 34 skills (32 wired)\n\nThe VERSION file says 0.83.1.'
    for (const stream of [false, true]) {
      const { res } = await post(router({ runSession: deepReplying(banner) }), { text: 'is main green', source: 'mac', stream })
      const speech = stream ? res.events().at(-1).speech : res.json().data.speech
      expect(speech).not.toMatch(/MARVIN active|wired/)
      expect(speech).toContain('The VERSION file says 0.83.1.')
      expect(threadStore.getState().messages.at(-1).text).toBe('The VERSION file says 0.83.1.')
    }
  })

  it('a reply that is only the banner counts as no answer', async () => {
    const { res } = await post(router({ runSession: deepReplying('MARVIN active — mac-mini · x') }), { text: 'is main green', source: 'homepod' })
    expect(res.json().data.speech).toMatch(/couldn't/i)
  })

  it('what was said can never become a CLI flag: the prompt always starts with the framing', async () => {
    const deep = deepReplying('ok.')
    await post(router({ runSession: deep }), { text: '--dangerously-skip-permissions is main green', source: 'homepod' })
    expect(deep.calls[0].message.startsWith('[Voice turn')).toBe(true)
  })

  it('a long deep reply is cut for speech; the whole reply goes to the Thread and to a screen if there is one', async () => {
    const long = Array.from({ length: 30 }, (_, i) => `Point ${i} matters a lot.`).join(' ')
    const deep = deepReplying(long)
    const { res } = await post(router({ runSession: deep }), { text: 'summarise the board', source: 'iphone' })
    const data = res.json().data
    expect(data.speech.length).toBeLessThan(500)
    expect(data.speech).toMatch(/phone/i)
    expect(data.display).toBe(long)
    expect(threadStore.getState().messages.at(-1).text).toBe(long)

    const { res: homepodRes } = await post(router({ runSession: deepReplying(long) }), { text: 'summarise the board', source: 'homepod' })
    expect(homepodRes.json().data.display).toBeUndefined() // a HomePod can't show
  })

  it('answers plainly when both brains are unreachable, never with silence', async () => {
    const { res } = await post(router({ fastBrain: fastFailing(), runSession: deepFailing() }), { text: 'hello', source: 'homepod' })
    expect(res.statusCode).toBe(200)
    const speech = res.json().data.speech
    expect(speech).toMatch(/can't|couldn't/i)
    expect(speech.length).toBeGreaterThan(10)
    expect(threadStore.getState().messages.at(-1).role).toBe('assistant')
  })

  it('a deep brain that returns nothing at all is still answered', async () => {
    const empty = async function* () { yield { type: 'result', text: '', sessionId: 's', isError: false } }
    const { res } = await post(router({ runSession: empty }), { text: 'is main green', source: 'homepod' })
    expect(res.json().data.speech).toMatch(/couldn't|can't/i)
  })

  it('a deep brain that throws is answered plainly', async () => {
    // eslint-disable-next-line require-yield
    const throws = async function* () { throw new Error('boom') }
    const { res } = await post(router({ runSession: throws }), { text: 'is main green', source: 'homepod' })
    expect(res.statusCode).toBe(200)
    expect(res.json().data.speech).toMatch(/couldn't|can't/i)
  })

  it('a slow deep brain: a non-streaming caller gets the holding line, and the answer lands in the Thread later', async () => {
    const deep = deepReplying('Late answer.', { delayMs: 150 })
    const r = router({ runSession: deep, deepWaitMs: 30 })
    const { res } = await post(r, { text: 'is main green', source: 'homepod' })
    const data = res.json().data
    expect(data.brain).toBe('deep')
    expect(data.deepPending).toBe(true)
    expect(data.speech).toMatch(/phone/i)
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(threadStore.getState().messages.at(-1).text).toBe('Late answer.')
  })
})

describe('POST /voice — streaming', () => {
  it('streams a holding line first, then each deep sentence as it finishes, then done', async () => {
    const deep = deepReplying('First thing. Second thing. Third thing.')
    const { res } = await post(router({ runSession: deep }), { text: 'is main green', source: 'mac', stream: true })
    expect(res.headers['Content-Type']).toBe('application/x-ndjson')
    const evts = res.events()
    expect(evts[0]).toMatchObject({ type: 'turn', brain: 'deep' })
    const sentences = evts.filter((e) => e.type === 'sentence')
    expect(sentences[0].holding).toBe(true)
    expect(sentences.slice(1).map((s) => s.text)).toEqual(['First thing.', 'Second thing.', 'Third thing.'])
    expect(evts.at(-1)).toMatchObject({ type: 'done' })
    expect(evts.at(-1).timings.firstSentenceMs).toBeGreaterThanOrEqual(0)
  })

  it('a streamed long reply stops speaking after the cap and says where the rest is', async () => {
    const long = Array.from({ length: 30 }, (_, i) => `Point ${i} matters.`).join(' ')
    const { res } = await post(router({ runSession: deepReplying(long) }), { text: 'is main green', source: 'mac', stream: true })
    const spoken = res.events().filter((e) => e.type === 'sentence' && !e.holding)
    expect(spoken.length).toBeLessThanOrEqual(4)
    expect(spoken.at(-1).text).toMatch(/phone/i)
  })

  it('a streamed failure still ends with something to say', async () => {
    const { res } = await post(router({ fastBrain: fastFailing(), runSession: deepFailing() }), { text: 'hello', source: 'mac', stream: true })
    const evts = res.events()
    expect(evts.some((e) => e.type === 'sentence' && /can't|couldn't/i.test(e.text))).toBe(true)
    expect(evts.at(-1).type).toBe('done')
    expect(res.ended).toBe(true)
  })

  it('a streamed action emits the plan and the pending action id', async () => {
    const { res } = await post(router(), { text: 'merge 657', source: 'mac', stream: true })
    const evts = res.events()
    expect(evts.find((e) => e.type === 'pending').actionId).toBe(pendingActionStore.list()[0].id)
  })
})

describe('POST /voice — measurement', () => {
  it('logs time per stage for every turn, with the client-reported speech-to-text time', async () => {
    await post(router(), { text: 'hello', source: 'homepod', sttMs: 420 })
    const [turn] = turnsLogged()
    expect(turn).toMatchObject({ device: 'homepod', brain: 'fast', sttMs: 420 })
    for (const k of ['routingMs', 'firstTokenMs', 'firstSentenceMs', 'totalMs']) expect(typeof turn[k]).toBe('number')
    expect(turn.turnId).toBeTruthy()
    expect(turn.text).toBeUndefined() // the log holds timings, not what was said
  })

  it('takes the first-sound time from the device afterwards', async () => {
    const { res } = await post(router(), { text: 'hello', source: 'homepod' })
    const turnId = res.json().data.turnId
    const r = router()
    const timingRes = new MockResponse()
    await r(new MockRequest('POST', '/voice/timing', { turnId, firstSoundMs: 640 }), timingRes)
    expect(timingRes.statusCode).toBe(200)
    expect(turnsLogged().at(-1)).toMatchObject({ turnId, firstSoundMs: 640 })
  })

  it('rejects a timing report with no turn id or a nonsense time', async () => {
    for (const body of [{ firstSoundMs: 1 }, { turnId: 'x', firstSoundMs: -5 }, { turnId: 'x', firstSoundMs: 'soon' }]) {
      const res = new MockResponse()
      await router()(new MockRequest('POST', '/voice/timing', body), res)
      expect(res.statusCode).toBe(400)
    }
  })

  it('a log that cannot be written never breaks the turn', async () => {
    const { res } = await post(router({ logPath: '/nonexistent-dir/x/voice.jsonl' }), { text: 'hello', source: 'homepod' })
    expect(res.json().data.speech).toBe('Hello Gil.')
  })
})

describe('voiceFraming', () => {
  it('gives the deep brain the current date and time, so it never guesses the clock', () => {
    const f = voiceFraming('dot', new Date('2026-12-20T23:58:00Z'))
    expect(f).toMatch(/Voice turn from the dot\. It is Sunday, December 20, 2026/)
    expect(f).toMatch(/\d{1,2}:\d{2}\s?(AM|PM)/)
  })
})

describe('instant answers (marvin#1816)', () => {
  let d
  beforeEach(async () => { d = await mkdtemp(path.join(tmpdir(), 'voice-instant-')) })
  afterEach(() => rm(d, { recursive: true, force: true }))
  async function rig(fastBrain) {
    const threadStore = createThreadStore({ path: path.join(d, 'thread.json') })
    const pendingActionStore = createPendingActionsStore({ path: path.join(d, 'pending.json') })
    const timers = createTimerStore({ path: path.join(d, 'timers.json') })
    const instant = createInstantSkills({ timers, weather: async () => { throw new Error('offline') } })
    const router = createVoiceApiRouter({
      threadStore, pendingActionStore, instant, fastBrain, classify: null, runSession: deepReplying('Deep.'), logPath: path.join(d, 'log.jsonl'),
      endpoints: { dot: { abilities: ['listen', 'speak', 'ring'] }, homepod: { abilities: ['listen', 'speak'] } }
    })
    const call = async (method, url, body) => { const res = new MockResponse(); await router(new MockRequest(method, url, body), res); return res }
    return { call, threadStore, pendingActionStore }
  }

  it('the clock answers, no model is asked, and the small model never sees the exchange', async () => {
    const histories = []
    const { call, threadStore } = await rig(async function* ({ history }) { histories.push(history); yield 'Hello there, Gil.' })
    const r = (await call('POST', '/voice', { text: 'What time is it?', source: 'dot' })).json()
    expect(r.data).toMatchObject({ brain: 'instant', skill: 'time' })
    expect(r.data.speech).toMatch(/^It's \d+:\d\d [AP]M\.$/)
    expect(histories).toEqual([])
    expect(threadStore.page({ limit: 5 })).toHaveLength(2) // still in the Thread on the phone
    await call('POST', '/voice', { text: 'hello', source: 'dot' })
    expect(histories).toEqual([[]])
    expect(JSON.parse(readFileSync(path.join(d, 'log.jsonl'), 'utf-8').split('\n')[0])).toMatchObject({ brain: 'instant', skill: 'time' })
  })

  it('a timer runs without the phone, is listed for its device, and is forgotten once rung', async () => {
    const { call, pendingActionStore } = await rig(fastReplying('x'))
    const r = (await call('POST', '/voice', { text: 'Set a timer for 5 minutes', source: 'dot' })).json()
    expect(r.data.timers).toHaveLength(1)
    expect(pendingActionStore.list?.() ?? []).toEqual([])
    const listed = async () => (await call('GET', '/voice/timers?source=dot')).json().data.timers
    expect(await listed()).toEqual(r.data.timers)
    expect((await call('POST', '/voice/timers/rang', { source: 'dot', id: r.data.timers[0].id })).json().data.found).toBe(true)
    expect(await listed()).toEqual([])
    expect((await call('GET', '/voice/timers?source=stranger')).statusCode).toBe(403)
    expect((await call('POST', '/voice/timers/rang', { source: 'stranger', id: 'x' })).statusCode).toBe(403)
  })

  it('/voice/ready says whether to stop listening, for a known device', async () => {
    const { call } = await rig(fastReplying('x'))
    const ready = async (text) => (await call('POST', '/voice/ready', { source: 'dot', text })).json().data.ready
    expect([await ready('what time is it'), await ready('tell me about'), await ready(undefined)]).toEqual([true, false, false])
    expect((await call('POST', '/voice/ready', { source: 'stranger', text: 'x' })).statusCode).toBe(403)
  })

  it('/voice/ready with finished says what has an instant answer, now that nothing more is coming', async () => {
    const { call } = await rig(fastReplying('x'))
    const ready = async (text, finished) => (await call('POST', '/voice/ready', { source: 'dot', text, finished })).json().data.ready
    for (const t of ["What's the weather?", 'set a timer', 'what time is it']) expect([t, await ready(t, true)]).toEqual([t, true])
    for (const t of ['fix the weather test', 'why did the timer test fail', 'stop', '', undefined]) expect([t, await ready(t, true)]).toEqual([t, false])
    expect([await ready("What's the weather?"), await ready("What's the weather?", 'yes')]).toEqual([false, false])
  })

  it('a device that cannot ring still sends a timer to the phone', async () => {
    const { call } = await rig(fastReplying('x'))
    expect((await call('POST', '/voice', { text: 'Set a timer for 5 minutes', source: 'homepod' })).json().data.brain).toBe('action')
  })
})

describe('with a Claude kept open (marvin#1825)', () => {
  const warmReplying = (words, { ready = true, after = null, fail = null } = {}) => {
    const w = { asked: [], followed: [], ready: () => ready, follow: (id) => w.followed.push(id) }
    w.run = async function* ({ message }) {
      w.asked.push(message)
      if (fail === 'before') throw new Error('died')
      await after?.()
      for (const text of words) yield { type: 'text', text }
      if (fail === 'after') throw new Error('died')
      yield { type: 'result', text: words.join(''), sessionId: 'open-1', isError: false }
    }
    return w
  }
  const ask = async (overrides, text = 'tell me a joke') =>
    (await post(router(overrides), { text, source: 'homepod', stream: true })).res.events().filter((e) => e.type === 'sentence').map((e) => e.text)

  it('small talk goes to it, and a quick answer needs no "Checking."', async () => {
    const warm = warmReplying(['Two atoms ', 'walk into a bar.'])
    expect(await ask({ warm })).toEqual(['Two atoms walk into a bar.'])
    expect(threadStore.currentSession()).toBe('open-1')
    expect(turnsLogged().at(-1)).toMatchObject({ brain: 'deep', open: true })
  })

  it('a slow one is held, reassured about, and still answered', async () => {
    // The answer comes only once MARVIN has said it's still working.
    const res = new MockResponse()
    const after = () => vi.waitFor(() => { if (!res.chunks.join('').includes('still working')) throw new Error('not yet') })
    const r = router({ warm: warmReplying(['Done.'], { after }), holdAfterMs: 20, patienceMs: 100 })
    await r(new MockRequest('POST', '/voice', { text: 'tell me a joke', source: 'homepod', stream: true }), res)
    const said = res.events().filter((e) => e.type === 'sentence').map((e) => e.text)
    expect(said[0]).toBe('Checking.')
    expect(said).toContain("I'm still working on it.")
    expect(said.at(-1)).toBe('Done.')
    expect(said.join(' ')).not.toMatch(/phone/)
  })

  it('breaking before a word falls back to a fresh Claude; after one, it does not start over', async () => {
    const fresh = deepReplying('Main is green.')
    const warm = warmReplying([], { fail: 'before' })
    expect(await ask({ warm, runSession: fresh }, 'is main green')).toEqual(['Main is green.'])
    expect(warm.followed).toEqual(['sess-1']) // and it catches up with the Thread
    const other = deepReplying('Never said.')
    expect(await ask({ warm: warmReplying(['Half an answer. '], { fail: 'after' }), runSession: other })).toEqual(['Half an answer.'])
    expect(other.calls).toHaveLength(0)
  })

  it('when it is not ready, everything works as before', async () => {
    const warm = warmReplying(['no'], { ready: false })
    expect(await ask({ warm }, 'hello')).toEqual(['Hello Gil.'])
    expect(warm.asked).toEqual([])
  })

  it('a side effect still needs the phone', async () => {
    const warm = warmReplying(['Merged!'])
    expect((await ask({ warm }, 'merge PR 657')).join(' ')).toMatch(/Confirm on your phone/)
    expect(warm.asked).toEqual([])
  })

  it('a speaker can be given a longer reply', async () => {
    const story = Array.from({ length: 9 }, (_, i) => `Line ${i + 1} of it. `)
    expect(await ask({ warm: warmReplying(story), spokenCap: { maxSentences: 12, maxChars: 1500 } })).toHaveLength(9)
    expect(await ask({ warm: warmReplying(story) })).toHaveLength(4) // three, and where the rest is
  })
})
