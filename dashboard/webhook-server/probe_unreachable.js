import http from 'http'
import https from 'https'
import { EventEmitter } from 'events'

// Extracted from approve_stream.js: test whether a machine is reachable by attempting a simple
// connection. Used by the lease logic (webhook server side) and the failover logic (Electron side).
// marvin#762: how long to wait for a connection before calling the machine unreachable.
export const CONNECT_TIMEOUT_MS = 4000

// Could not reach the target (refused, no route, no answer to connect): `unreachable: true`.
// Marked with the OS's error code; an error after the connection is never marked unreachable.
function unreachable(err, code = err?.code) {
  return Object.assign(err instanceof Error ? err : new Error(String(err)), { unreachable: true, code })
}

// Create a probe function that tests reachability to a URL by opening a connection
// and immediately closing it. Returns { ok: true } if reachable, { ok: false, unreachable: true, code: ... }
// if unreachable, { ok: false, unreachable: false } for other errors.
export function createProbeUnreachable({ connectTimeoutMs = CONNECT_TIMEOUT_MS, request = null } = {}) {
  return (targetUrl) => {
    return new Promise((resolve) => {
      let target
      try {
        target = new URL(targetUrl)
      } catch {
        resolve({ ok: false, unreachable: false, error: 'invalid URL' })
        return
      }

      const send = request || (target.protocol === 'https:' ? https.request : http.request)
      let answered = false, started = false, connectTimer = null
      const done = (v) => {
        clearTimeout(connectTimer)
        if (!answered) {
          answered = true
          resolve(v)
        }
      }

      const req = send(target, { method: 'HEAD' }, (res) => {
        started = true
        try { res.resume() } catch {} // consume response to prevent leaks
        try { res.destroy() } catch {}
        done({ ok: true })
      })

      req.on('socket', (socket) => {
        if (socket) {
          socket?.once?.('connect', () => { clearTimeout(connectTimer) })
        }
      })

      req.on('error', (e) => {
        if (started) {
          done({ ok: false, unreachable: false, error: 'connection error after started' })
        } else {
          done({ ok: false, unreachable: true, code: e?.code || 'UNKNOWN' })
        }
      })

      // Timeout can fire at any point: before connect (network unreachable) or after
      // connect but before response (server not responding). Both are treated as unreachable.
      req.on('timeout', () => {
        done({ ok: false, unreachable: true, code: 'ETIMEDOUT' })
        try { req.destroy() } catch {}
      })

      if (Number.isFinite(connectTimeoutMs) && connectTimeoutMs > 0) {
        connectTimer = setTimeout(() => {
          if (!answered) {
            done({ ok: false, unreachable: true, code: 'ETIMEDOUT' })
            try { req.destroy() } catch {}
          }
        }, connectTimeoutMs)
        connectTimer.unref?.()
        req.setTimeout(connectTimeoutMs)
      }

      req.end()
    })
  }
}
