import http from 'http'
import https from 'https'
import { approveMr, describeApproveFailure } from './mr_review.js'
import { getJson } from './merge_failover.js'
import { DEFAULT_MAX_MERGING_MS } from './merge_ops.js'

// Approve, with the merge's progress pushed as it happens (marvin#568). Asks the webhook for its streamed answer
// (webhook-server/merge_progress.js approveResponder): one {type:"progress"} line per stage event, handed to
// onEvent, then one {type:"result"} line, which resolves or throws exactly as approveMr does.
//
// node:http, not fetch: fetch gives up on a response after 5 minutes without headers or body (undici's defaults),
// and a retested merge can take longer than that. Here the only end is the webhook's.
//
// The stream ending with no result means the webhook went away mid-merge (restarted, crashed, the Mac slept):
// resolves { merged: false, interrupted: true } at once, instead of the card reading "Merging…" for 45 minutes.
// An older webhook that answers plain JSON is handled the old way, so the two can be updated in any order.
export const MAX_LINE = 64 * 1024
// marvin#762: how long to wait for a connection before calling the machine unreachable. A powered-off Mac on Tailscale
// never refuses, it just doesn't answer, and the OS would wait about 75 s; the owner was clicking Approve again by then.
export const CONNECT_TIMEOUT_MS = 4000
// marvin#1488: dead-socket watchdog and follow-after-drop parameters.
export const DEAD_SOCKET_MS = 30_000
export const FOLLOW_POLL_MS = 5_000
export const FOLLOW_PROBE_TIMEOUT_MS = 3_000

// Could not reach the webhook (refused, no route, no answer to connect): nothing was sent, so another machine may
// merge it instead. Marked `unreachable`, with the OS's code; an error after the connection is never marked.
function unreachable(err, code = err?.code) {
  return Object.assign(err instanceof Error ? err : new Error(String(err)), { unreachable: true, code })
}

// What a /merge-progress answer says about THIS attempt (marvin#1488, #1562 review). The webhook answers
// { merge: { url, progress, machine, at } } (merge_stage_relay.createLiveMerges) and keeps finished entries for late
// readers, so an entry counts only if it is this attempt: its progress id matches the stream's events, or, before any
// event arrived, it was updated after this request began. Returns null (nothing known yet), or a finished answer.
export function followedOutcome(answer, { attemptId = null, since = 0 } = {}) {
  const entry = answer && typeof answer === 'object' ? answer.merge : null
  if (!entry || typeof entry !== 'object') return null
  const progress = entry.progress && typeof entry.progress === 'object' ? entry.progress : entry
  if (attemptId ? progress.id !== attemptId : !(Number(entry.at) >= since)) return null
  if (!progress.outcome) return { running: true, progress }
  if (progress.outcome === 'merged') return { merged: true, reengaged: false, reason: null }
  const failed = Object.values(progress.stages || {}).find((st) => st?.state === 'failed')
  // A resolved answer, like a send-back: whether it was sent back or refused isn't in the progress record (null).
  return { merged: false, reengaged: null, followed: true, reason: failed?.detail || 'The merge did not merge; its record names no reason. See the PR.' }
}

const LOST = 'Lost contact with the merge service and could not verify the status. Approve again.'

export function approveMrStream(prUrl, webhookUrl, { onEvent = () => {}, onProgress = () => {}, onLostContact = () => {}, request = null, connectTimeoutMs = CONNECT_TIMEOUT_MS, followMaxMs = DEFAULT_MAX_MERGING_MS, deadSocketMs = DEAD_SOCKET_MS, now = Date.now, sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}) {
  return new Promise((resolve, reject) => {
    let target
    try { target = new URL(webhookUrl) } catch { reject(new Error(`Not a webhook URL: ${webhookUrl}`)); return }
    const send = request || (target.protocol === 'https:' ? https.request : http.request)
    const body = JSON.stringify({ pr_url: prUrl })
    const requestedAt = now()
    let answered = false, started = false, connected = false, connectTimer = null, deadSocketTimer = null
    let following = false, attemptId = null, req = null, res = null
    const done = (fn, v) => { clearTimeout(connectTimer); clearTimeout(deadSocketTimer); if (!answered) { answered = true; fn(v) } }

    const probe = async (pathname, search = '') => {
      const u = new URL(webhookUrl)
      u.pathname = pathname
      u.search = search
      return getJson(u.toString(), {}, FOLLOW_PROBE_TIMEOUT_MS)
    }

    // Bounded follow after contact is lost (marvin#1488): /merge-progress for this attempt's outcome, /inflight for
    // whether it still runs. The bound counts from the loss, not the request (#1562). When both probes answer and
    // neither knows this merge, the webhook restarted and forgot it: interrupted at once, not after the bound.
    const followAfterDrop = async () => {
      const lostAt = now()
      while (!answered && now() - lostAt < followMaxMs) {
        let progressAnswered = false, inflightAnswered = false, known = false
        try {
          const found = followedOutcome(await probe('/merge-progress', `?url=${encodeURIComponent(prUrl)}`), { attemptId, since: requestedAt })
          progressAnswered = true
          if (found?.running) {
            known = true
            try { onProgress(found.progress) } catch { /* a listener never stops */ }
          } else if (found) return found
        } catch { /* unreachable: the webhook may be restarting */ }
        try {
          const inflight = await probe('/inflight')
          inflightAnswered = true
          if (inflight && typeof inflight === 'object' && prUrl in inflight) known = true
        } catch { /* unreachable */ }
        if (progressAnswered && inflightAnswered && !known) return null
        await sleep(FOLLOW_POLL_MS)
      }
      return null
    }

    // One follow per request, however contact was lost (watchdog, end, aborted, close, error), so no duplicate loops
    // or notices (#1562). The dead connection is closed: a half-open socket must not linger or feed a settled answer.
    const lostContact = () => {
      if (answered || following) return
      following = true
      clearTimeout(deadSocketTimer)
      try { res?.destroy() } catch { /* already gone */ }
      try { req?.destroy() } catch { /* already gone */ }
      try { onLostContact() } catch { /* a listener never stops */ }
      followAfterDrop().then(
        (result) => done(resolve, result || { merged: false, interrupted: true, reason: LOST }),
        (e) => done(reject, e)
      )
    }

    // Dead-socket watchdog, on the streamed answer only: an older webhook's plain JSON is silent until the merge ends.
    const armDeadSocketWatch = () => {
      if (following || answered) return
      clearTimeout(deadSocketTimer)
      deadSocketTimer = setTimeout(lostContact, deadSocketMs)
    }

    req = send(target, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson', 'Content-Length': Buffer.byteLength(body) } }, (response) => {
      res = response
      started = true
      const type = String(res.headers['content-type'] || '')
      if (!type.includes('application/x-ndjson')) {
        // An older webhook: one plain JSON answer, read through the same code approveMr uses.
        let raw = ''
        res.setEncoding('utf8')
        res.on('data', (c) => { if (raw.length < 1024 * 1024) raw += c })
        res.on('end', () => {
          const response = { ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, json: async () => JSON.parse(raw) }
          approveMr(prUrl, webhookUrl, async () => response).then((v) => done(resolve, v), (e) => done(reject, e))
        })
        res.on('error', (e) => done(reject, e))
        return
      }
      armDeadSocketWatch()
      let buf = ''

      const line = (text) => {
        if (!text.trim()) return
        let msg
        try { msg = JSON.parse(text) } catch { return } // a garbled line is skipped, never fatal
        if (msg?.type === 'progress' && msg.event && typeof msg.event === 'object') {
          if (!attemptId && typeof msg.event.id === 'string') attemptId = msg.event.id   // this attempt, for following
          try { onEvent(msg.event) } catch { /* a listener's mistake never stops the merge's answer */ }
        } else if (msg?.type === 'ping') {
          // keepalive ping, just ignore
        } else if (msg?.type === 'result') {
          const status = Number(msg.status)
          if (status >= 200 && status < 300) done(resolve, msg.body)
          else {
            const error = new Error(describeApproveFailure(status, msg.body))
            if (msg.body && msg.body.code) error.payload = msg.body
            done(reject, error)
          }
        }
      }
      res.setEncoding('utf8')
      res.on('data', (chunk) => {
        if (following) return   // the follow owns the answer now
        armDeadSocketWatch()
        buf += chunk
        let i
        while ((i = buf.indexOf('\n')) >= 0) { line(buf.slice(0, i)); buf = buf.slice(i + 1) }
        if (buf.length > MAX_LINE) buf = '' // one absurd line cannot grow without bound
      })
      const ended = () => {
        if (buf && !following) { line(buf); buf = '' }
        // Stream dropped with no result: follow at once, without waiting for the dead-socket watchdog.
        lostContact()
      }
      res.on('end', ended)
      res.on('aborted', ended)
      res.on('close', ended)
      res.on('error', ended)
    })
    // Could not reach the webhook at all: nothing started, so this is an error, not an interruption. Once the answer
    // had started, a dropped connection is the webhook going away mid-merge.
    // marvin#762: an error before the socket connected means the request never left; that one is `unreachable`.
    req.on('socket', (socket) => {
      if (socket && socket.connecting === false) connected = true // a reused keep-alive socket is already connected
      else socket?.once?.('connect', () => { connected = true; clearTimeout(connectTimer) })
    })
    req.on('error', (e) => {
      if (!started) {
        done(reject, connected ? e : unreachable(e))
      } else {
        lostContact()   // started, then errored mid-merge: follow to find the outcome
      }
    })
    if (Number.isFinite(connectTimeoutMs) && connectTimeoutMs > 0) {
      connectTimer = setTimeout(() => {
        if (connected || started) return
        const e = unreachable(new Error(`No answer from ${target.host} within ${Math.round(connectTimeoutMs / 1000)} s`), 'ETIMEDOUT')
        done(reject, e)
        try { req.destroy(e) } catch { /* already gone */ }
      }, connectTimeoutMs)
      connectTimer.unref?.()
    }
    req.end(body)
  })
}
