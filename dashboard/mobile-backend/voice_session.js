// One Claude kept open for voice (marvin #1825). A fresh `claude -p` takes about 14 s to its first word on the Mini:
// it starts up, runs MARVIN's session-start checks and reads its memory. One that is already open takes about 0.6 s.
//
// It is the same session a fresh run would use (the Thread's), with the same read-only tools and nothing more.
// One turn at a time. When it can't take a turn (starting, busy, crashed) the caller starts a fresh Claude as before.
import { spawn } from 'child_process'
import { createInterface } from 'readline'
import { homedir } from 'os'
import { createEventReader, readOnlyArgs, resolveClaudeBinary } from './session_runner.js'

const OPENING = '[The voice session is opening. Nobody is listening yet. Reply with the one word Ready.]'
const RETRY_MS = [5_000, 30_000, 120_000, 600_000]

export function createWarmSession({
  spawnFn = spawn, cwd = homedir(), env = process.env, openTimeoutMs = 90_000, turnTimeoutMs = 300_000, maxTurns = 60, retryMs = RETRY_MS, log = console.error
} = {}) {
  let live = null       // { child, sessionId, thread, ready, turn, turns }
  let failures = 0
  let retry = null
  let stopped = false

  function drop(s, why) {
    if (live !== s) return
    live = null
    clearTimeout(s.timer)
    s.turn?.push(null)
    try { s.child.kill() } catch { /* already gone */ }
    if (stopped || !why) return
    const wait = retryMs[Math.min(failures++, retryMs.length - 1)]
    log(`voice: the open session ended (${why}); opening another in ${Math.round(wait / 1000)} s`)
    const next = s.thread
    clearTimeout(retry)
    retry = setTimeout(() => open(next), wait)
    retry.unref?.()
  }

  function send(s, text) {
    s.child.stdin.write(JSON.stringify({ type: 'user', message: { role: 'user', content: text } }) + '\n')
  }

  function open(sessionId = null) {
    clearTimeout(retry)
    if (stopped) return
    if (live) drop(live, null)
    let child
    try {
      child = spawnFn(resolveClaudeBinary(), [
        '-p', '--input-format', 'stream-json', ...readOnlyArgs(), ...(sessionId ? ['--resume', sessionId] : [])
      ], { cwd, env: { ...env, MARVIN_LAUNCH_KIND: 'interactive' }, stdio: ['pipe', 'pipe', 'ignore'] })
    } catch (err) {
      log(`voice: could not open a session: ${err.message}`)
      return
    }
    // `thread` is the Thread's session as of the last turn: what a turn must be asking for to belong here.
    const s = { child, thread: sessionId, sessionId, ready: false, turn: null, turns: 0 }
    live = s
    s.timer = setTimeout(() => drop(s, 'it took too long to open'), openTimeoutMs)
    child.on('error', (err) => drop(s, err.message))
    child.on('exit', (code) => drop(s, `exit ${code}`))
    child.stdin.on('error', () => {})   // the exit handler reports it
    const read = createEventReader()
    createInterface({ input: child.stdout, crlfDelay: Infinity }).on('line', (line) => {
      for (const evt of read(line)) {
        if (evt.sessionId) s.sessionId = evt.sessionId
        if (s.turn) s.turn.push(evt)
        else if (evt.type === 'result' && !s.ready) {
          clearTimeout(s.timer)
          if (evt.isError) return drop(s, 'it opened with an error')
          s.ready = true
          failures = 0
        }
      }
    })
    send(s, OPENING)
  }

  return {
    open,
    // Can it take a turn in this session right now?
    ready: (sessionId) => !!live && live.ready && !live.turn && (sessionId ?? null) === (live.thread ?? null),
    // After a turn elsewhere moved the Thread to another session: follow it.
    follow(sessionId) {
      if (live && !live.turn && live.thread !== sessionId) open(sessionId)
    },
    // The same events runSession yields. Throws if the session dies mid-turn.
    async *run({ message }) {
      const s = live
      if (!s?.ready || s.turn) throw new Error('the open session is not free')
      const queue = []
      let wake = null
      s.turn = { push(evt) { queue.push(evt); wake?.() } }
      send(s, message)
      s.timer = setTimeout(() => drop(s, 'a turn hung'), turnTimeoutMs)
      let over = false
      try {
        while (true) {
          while (!queue.length) await new Promise((r) => { wake = r })
          const evt = queue.shift()
          if (evt === null) { over = true; throw new Error('the open session ended during a turn') }
          if (evt.type === 'result') { over = true; s.thread = evt.sessionId || s.sessionId }
          yield evt
          if (over) return
        }
      } finally {
        clearTimeout(s.timer)
        s.turn = null
        if (!over) drop(s, 'a turn was abandoned')   // its late words must not reach the next question
        else if (++s.turns >= maxTurns && live === s) open(s.sessionId)   // a fresh process now and then
      }
    },
    close() { stopped = true; clearTimeout(retry); if (live) drop(live, null) }
  }
}
