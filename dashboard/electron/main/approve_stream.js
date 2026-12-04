import http from 'http'
import https from 'https'
import { approveMr, describeApproveFailure } from './mr_review.js'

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
//
// marvin#766 workaround: when the stream drops mid-merge, follow up with bounded polling (GET /merge-progress, then GET /inflight)
// to check if the merge is still in flight on the webhook. If found, adoptions of its progress keep the card updates flowing.
export const MAX_LINE = 64 * 1024
// marvin#762: how long to wait for a connection before calling the machine unreachable. A powered-off Mac on Tailscale
// never refuses, it just doesn't answer, and the OS would wait about 75 s; the owner was clicking Approve again by then.
export const CONNECT_TIMEOUT_MS = 4000
// marvin#766: how long to wait for a webhook response before the dead-socket watchdog starts polling for inflight merges.
export const DEAD_SOCKET_MS = 90_000
// marvin#766 follow-up: polling intervals and probe timeouts for lost-contact recovery.
export const FOLLOW_POLL_MS = 5000
export const FOLLOW_PROBE_TIMEOUT_MS = 3000

// Could not reach the webhook (refused, no route, no answer to connect): nothing was sent, so another machine may
// merge it instead. Marked `unreachable`, with the OS's code; an error after the connection is never marked.
function unreachable(err, code = err?.code) {
  return Object.assign(err instanceof Error ? err : new Error(String(err)), { unreachable: true, code })
}

// marvin#766 follow-up: when the stream drops, poll the webhook for the merge's current state.
async function resultFromProgress(prUrl, progressData) {
  if (!progressData || typeof progressData !== 'object') return null
  const p = progressData
  if (p.outcome === 'merged') return { merged: true, reengaged: false, reason: null }
  if (p.outcome === 'failed') return { merged: false, reengaged: p.reengaged ?? false, reason: p.stages?.failed?.detail || 'The merge failed.' }
  return null
}

export function approveMrStream(prUrl, webhookUrl, { onEvent = () => {}, onProgress = () => {}, onLostContact = () => {}, request = null, connectTimeoutMs = CONNECT_TIMEOUT_MS, deadSocketMs = DEAD_SOCKET_MS, followPollMs = FOLLOW_POLL_MS, followProbeTimeoutMs = FOLLOW_PROBE_TIMEOUT_MS, followMaxMs = 45 * 60_000 } = {}) {
  return new Promise((resolve, reject) => {
    let target
    try { target = new URL(webhookUrl) } catch { reject(new Error(`Not a webhook URL: ${webhookUrl}`)); return }
    const send = request || (target.protocol === 'https:' ? https.request : http.request)
    const body = JSON.stringify({ pr_url: prUrl })
    let answered = false, started = false, connected = false, connectTimer = null, deadSocketTimer = null
    let lastSeenId = null

    const interrupted = () => done(resolve, { merged: false, interrupted: true, reason: 'The merge was interrupted when the webhook restarted. Approve again.' })
    const done = (fn, v) => {
      clearTimeout(connectTimer)
      clearTimeout(deadSocketTimer)
      if (!answered) { answered = true; fn(v) }
    }

    const followAfterDrop = async () => {
      const baseUrl = webhookUrl.replace(/\/approve$/, '')
      const startMs = Date.now()
      try {
        // Poll /merge-progress first (the merge server's live state)
        while (Date.now() - startMs < followMaxMs && !answered) {
          try {
            const res = await fetch(`${baseUrl}/merge-progress?url=${encodeURIComponent(prUrl)}`, {
              signal: AbortSignal.timeout(followProbeTimeoutMs)
            })
            if (res.ok) {
              const data = await res.json()
              const merge = data?.merge
              if (merge?.progress) {
                lastSeenId = merge.progress.id
                try { onProgress(merge.progress) } catch { }
                const result = await resultFromProgress(prUrl, merge.progress)
                if (result) return done(resolve, result)
              }
            }
          } catch { /* next poll */ }

          // Poll /inflight (interrupted or not-yet-adopted merges)
          if (!answered) {
            try {
              const res = await fetch(`${baseUrl}/inflight`, {
                signal: AbortSignal.timeout(followProbeTimeoutMs)
              })
              if (res.ok) {
                const inflight = await res.json()
                const entry = inflight[prUrl]
                if (entry && (!lastSeenId || entry.id !== lastSeenId)) {
                  lastSeenId = entry.id
                  try { onProgress({ id: entry.id, seq: entry.seq || 0, stage: entry.stage || 'queued', state: 'running' }) } catch { }
                }
              }
            } catch { /* next poll */ }
          }

          if (!answered && Date.now() - startMs < followMaxMs) {
            await new Promise((r) => setTimeout(r, followPollMs))
          }
        }
      } catch { /* the follow-up is best-effort */ }
    }

    const req = send(target, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson', 'Content-Length': Buffer.byteLength(body) } }, (res) => {
      started = true
      clearTimeout(deadSocketTimer)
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
      let buf = ''
      const line = (text) => {
        if (!text.trim()) return
        let msg
        try { msg = JSON.parse(text) } catch { return } // a garbled line is skipped, never fatal
        if (msg?.type === 'progress' && msg.event && typeof msg.event === 'object') {
          lastSeenId = msg.event.id
          try { onEvent(msg.event) } catch { /* a listener's mistake never stops the merge's answer */ }
        } else if (msg?.type === 'result') {
          const status = Number(msg.status)
          if (status >= 200 && status < 300) done(resolve, msg.body)
          else {
            const error = new Error(describeApproveFailure(status, msg.body))
            if (msg.body && msg.body.code) error.payload = msg.body
            done(reject, error)
          }
        } else if (msg?.type === 'ping') {
          // Keepalive ping; acknowledged by simply continuing to read
        }
      }
      res.setEncoding('utf8')
      res.on('data', (chunk) => {
        buf += chunk
        let i
        while ((i = buf.indexOf('\n')) >= 0) { line(buf.slice(0, i)); buf = buf.slice(i + 1) }
        if (buf.length > MAX_LINE) buf = '' // one absurd line cannot grow without bound
      })
      const ended = () => {
        if (answered) return
        if (buf) { line(buf); buf = '' }
        try { onLostContact() } catch { }
        followAfterDrop().then(() => {
          if (!answered) interrupted()
        }).catch(() => {
          if (!answered) interrupted()
        })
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
    req.on('error', (e) => (started ? interrupted() : done(reject, connected ? e : unreachable(e))))
    if (Number.isFinite(connectTimeoutMs) && connectTimeoutMs > 0) {
      connectTimer = setTimeout(() => {
        if (connected || started) return
        const e = unreachable(new Error(`No answer from ${target.host} within ${Math.round(connectTimeoutMs / 1000)} s`), 'ETIMEDOUT')
        done(reject, e)
        try { req.destroy(e) } catch { /* already gone */ }
      }, connectTimeoutMs)
      connectTimer.unref?.()
    }
    // marvin#766: if the stream goes silent for deadSocketMs without a result, start polling for the merge server's state
    if (Number.isFinite(deadSocketMs) && deadSocketMs > 0) {
      deadSocketTimer = setTimeout(() => {
        if (answered || !started) return
        followAfterDrop()
      }, deadSocketMs)
      deadSocketTimer.unref?.()
    }
    req.end(body)
  })
}
