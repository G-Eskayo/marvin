// The voice endpoint for callers on this machine (marvin #1810): marvin-satellite, which speaks for the Dots.
//
// The mobile backend serves /voice on the Tailscale address behind its device gate (ADR 0043). A caller on the
// same Mac can't pass that gate (its own `tailscale whois` names no phone), and it doesn't need to: this listens
// on 127.0.0.1 only, so nothing off the machine reaches it, and it serves /voice and /voice/timing and nothing
// else. Same router, same Thread and pending-action stores, so a question asked on a Dot shows on the phone.
//
//   VOICE_LOCAL_PORT          port, default 7881
//   VOICE_LOCAL_DEEP_WAIT_MS  how long a turn waits for the deep brain before "I'll put it in the Thread";
//                             a Dot shows a thinking ring, so it can wait longer than a Siri Shortcut (default 25000)
import { createServer } from 'http'
import { fileURLToPath } from 'url'
import { createThreadStore } from './thread_store.js'
import { createPendingActionsStore } from './pending_actions.js'
import { createVoiceApiRouter } from './voice_api.js'
import { warmFastBrainWithRetry } from './fast_brain.js'
import { createWarmSession } from './voice_session.js'

export const LOCAL_HOST = '127.0.0.1'

export function createVoiceLocalServer(opts = {}) {
  const threadStore = opts.threadStore || (opts.router ? null : createThreadStore())
  if (opts.warm) opts.warm.open(threadStore?.currentSession() ?? null)
  const router = opts.router || createVoiceApiRouter({
    threadStore,
    warm: opts.warm,
    spokenCap: { maxSentences: 12, maxChars: 1500 },
    pendingActionStore: opts.pendingActionStore || createPendingActionsStore(),
    deepWaitMs: opts.deepWaitMs ?? 25000,
    // A slow answer is spoken when it's ready. The Dot's controller drops audio that is quiet for 60 s, so MARVIN says
    // it's still working well before that.
    deepStreamMaxMs: opts.deepStreamMaxMs ?? 180000,
    patienceMs: opts.patienceMs ?? 20000
  })
  return createServer(async (req, res) => {
    try {
      if (await router(req, res)) return
      res.writeHead(404, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'not found' }))
    } catch (err) {
      console.error(`voice-local: ${err.stack || err.message}`)
      if (!res.headersSent) res.writeHead(500, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ ok: false, error: 'internal' }))
    }
  })
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const port = Number(process.env.VOICE_LOCAL_PORT || 7881)
  const deepWaitMs = Number(process.env.VOICE_LOCAL_DEEP_WAIT_MS || 25000)
  createVoiceLocalServer({ deepWaitMs, warm: createWarmSession() }).listen(port, LOCAL_HOST, () => {
    console.log(`Voice endpoint (this machine only) on http://${LOCAL_HOST}:${port}/voice`)
  })
  // Load the fast brain now: the first turn's 1.5 s first-token budget can't cover a cold load (ADR 0075 point 5),
  // and a turn that times out cancels the load, so without this it never warms.
  warmFastBrainWithRetry().then((ok) => console.log(`Voice fast brain ${ok ? 'warm' : 'not reachable (turns will go to the deep brain)'}`))
}
