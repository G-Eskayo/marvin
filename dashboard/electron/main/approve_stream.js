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

// Extract the result from a progress snapshot, matching merge_ops.js.
function resultFromProgress(progress) {
  if (!progress || typeof progress !== 'object') return null
  const failed = Object.values(progress.stages || {}).find((s) => s?.state === 'failed')
  return failed?.detail || null
}

export function approveMrStream(prUrl, webhookUrl, { onEvent = () => {}, onProgress = () => {}, onLostContact = () => {}, request = null, connectTimeoutMs = CONNECT_TIMEOUT_MS, followMaxMs = DEFAULT_MAX_MERGING_MS, sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}) {
  return new Promise((resolve, reject) => {
    let target
    try { target = new URL(webhookUrl) } catch { reject(new Error(`Not a webhook URL: ${webhookUrl}`)); return }
    const send = request || (target.protocol === 'https:' ? https.request : http.request)
    const body = JSON.stringify({ pr_url: prUrl })
    let answered = false, started = false, connected = false, connectTimer = null, deadSocketTimer = null, lastDataTime = Date.now()
    const done = (fn, v) => { clearTimeout(connectTimer); clearTimeout(deadSocketTimer); if (!answered) { answered = true; fn(v) } }

    // Dead-socket watchdog: if no data for DEAD_SOCKET_MS, assume connection is dead and follow.
    const startDeadSocketWatch = () => {
      if (deadSocketTimer) clearTimeout(deadSocketTimer)
      deadSocketTimer = setTimeout(() => {
        if (!answered) {
          try { onLostContact() } catch { /* a listener never stops */ }
          followAfterDrop().then(
            (result) => {
              if (result?.merged === true) {
                done(resolve, { merged: true, reengaged: false, reason: null })
              } else if (result?.reason) {
                const error = new Error(result.reason)
                done(reject, error)
              } else {
                done(resolve, { merged: false, interrupted: true, reason: 'Lost contact with the merge service and could not verify the status. Approve again.' })
              }
            },
            (e) => done(reject, e)
          )
        }
      }, DEAD_SOCKET_MS)
    }

    // marvin#1488: bounded loop to follow a merge after the stream drops, checking /merge-progress then /inflight.
    const startMs = Date.now()
    const followAfterDrop = async () => {
      let lastProgress = null
      let shouldContinue
      while (!answered && Date.now() - startMs < followMaxMs) {
        shouldContinue = false
        try {
          const progressUrl = new URL(webhookUrl)
          progressUrl.pathname = '/merge-progress'
          progressUrl.search = `?url=${encodeURIComponent(prUrl)}`
          const progress = await getJson(progressUrl.toString(), {}, FOLLOW_PROBE_TIMEOUT_MS)
          if (progress?.merge) {
            lastProgress = progress.merge
            try { onProgress(progress.merge) } catch { /* a listener never stops */ }
            if (progress.merge.outcome) {
              const detail = resultFromProgress(progress.merge)
              if (progress.merge.outcome === 'merged') return { merged: true, reengaged: false, reason: null }
              if (detail) return { merged: false, reason: detail, reengaged: false }
            }
          }
        } catch { /* probe failed, try inflight */ }

        try {
          const inflightUrl = new URL(webhookUrl)
          inflightUrl.pathname = '/inflight'
          const inflight = await getJson(inflightUrl.toString(), {}, FOLLOW_PROBE_TIMEOUT_MS)
          if (inflight && prUrl in inflight) {
            shouldContinue = true
          }
        } catch { /* inflight probe failed */ }

        await sleep(FOLLOW_POLL_MS)
        if (shouldContinue) continue
      }
      return null
    }

    const req = send(target, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson', 'Content-Length': Buffer.byteLength(body) } }, (res) => {
      started = true
      lastDataTime = Date.now()
      startDeadSocketWatch()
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
        lastDataTime = Date.now() // reset dead-socket debounce on every chunk
        startDeadSocketWatch()
        buf += chunk
        let i
        while ((i = buf.indexOf('\n')) >= 0) { line(buf.slice(0, i)); buf = buf.slice(i + 1) }
        if (buf.length > MAX_LINE) buf = '' // one absurd line cannot grow without bound
      })
      const ended = () => {
        if (buf) { line(buf); buf = '' }
        if (!answered) {
          // Stream dropped with no result; immediately start following, don't wait for dead-socket timeout
          try { onLostContact() } catch { /* a listener never stops */ }
          followAfterDrop().then(
            (result) => {
              if (result?.merged === true) {
                done(resolve, { merged: true, reengaged: false, reason: null })
              } else if (result?.reason) {
                const error = new Error(result.reason)
                done(reject, error)
              } else {
                done(resolve, { merged: false, interrupted: true, reason: 'Lost contact with the merge service and could not verify the status. Approve again.' })
              }
            },
            (e) => done(reject, e)
          )
        }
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
      } else if (!answered) {
        // Stream started but errored mid-merge; follow to find the outcome
        try { onLostContact() } catch { /* a listener never stops */ }
        followAfterDrop().then(
          (result) => {
            if (result?.merged === true) {
              done(resolve, { merged: true, reengaged: false, reason: null })
            } else if (result?.reason) {
              const error = new Error(result.reason)
              done(reject, error)
            } else {
              done(resolve, { merged: false, interrupted: true, reason: 'Lost contact with the merge service and could not verify the status. Approve again.' })
            }
          },
          (err) => done(reject, err)
        )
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
