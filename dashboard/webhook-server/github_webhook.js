import { readFileSync, writeFileSync } from 'fs'
import { createHmac, timingSafeEqual } from 'crypto'
import { allowedPeerAddress } from './merge_stage_relay.js'
import path from 'path'

// GitHub webhook signature verification and delivery deduplication for real push notifications.
// HMAC-checked against a shared secret (~/.claude/.github-webhook-secret) and relayed to peers
// if they can receive webhooks directly (ADR 0075: Triggers over polling).
//
//   verifySignature(secret, payload, signature): throws if the signature doesn't match.
//   readRawBody(req, limit): returns the raw body bytes, to preserve them for HMAC.
//   GITHUB_WEBHOOK_MAX_BODY: 25 MB per GitHub (https://docs.github.com/webhooks/using-webhooks/validating-webhook-deliveries).
//   WEBHOOK_EVENTS: the events this server listens for (push, pull_request, issues, check_run, check_suite).
//   repoFromPayload(body): extracts the repo from the parsed webhook body.
//   createDeliveryDedup(): deduplicates webhook deliveries by ID across a 24h window.
//   loadGithubWebhookSecret(env, home, read): mirrors loadGhToken() pattern.
//   handleGithubWebhookRequest(req, body, opts): all-in-one handler; calls onChange and relay.
//   cleanRelayMessage(body): sanitizes a /github-webhook-relay message.
//   createChangeRelay(opts): posts relay messages to peers, signed with the shared secret.
//   signRelay(secret, raw) / handleRelayRequest(req, opts): the /github-webhook-relay endpoint. Signed with the shared
//     secret and never trusted from loopback: Tailscale Funnel delivers public traffic from 127.0.0.1 (#1572 review).

export const GITHUB_WEBHOOK_MAX_BODY = 1024 * 1024 // 1 MB; real payloads are < 100 KB
export const WEBHOOK_EVENTS = new Set(['push', 'pull_request', 'issues', 'check_run', 'check_suite'])

export function verifySignature(secret, rawPayload, signature) {
  if (!signature) throw new Error('no signature')
  if (!signature.startsWith('sha256=')) throw new Error('invalid signature format')
  const hash = createHmac('sha256', secret).update(rawPayload).digest('hex')
  const expected = Buffer.from(`sha256=${hash}`)
  const actual = Buffer.from(signature)
  if (expected.length !== actual.length) throw new Error('signature mismatch')
  if (!timingSafeEqual(expected, actual)) throw new Error('signature mismatch')
}

export function readRawBody(req, limit, checkHeadersFn) {
  return new Promise((resolve, reject) => {
    const buffers = []
    let totalBytes = 0
    req.on('data', (chunk) => {
      buffers.push(chunk)
      totalBytes += chunk.length
      if (totalBytes > limit) {
        reject(new Error('Body too large'))
        req.destroy()
      }
    })
    req.on('end', () => resolve(Buffer.concat(buffers)))
    req.on('error', reject)
  })
}

export function repoFromPayload(body) {
  if (!body || typeof body !== 'object') return null
  if (typeof body.repository?.full_name === 'string') return body.repository.full_name
  return null
}

export function createDeliveryDedup(window = 24 * 3600 * 1000) {
  const seen = new Map() // id -> timestamp
  return function dedup(deliveryId) {
    const now = Date.now()
    // Clean up expired entries first, so we can re-allow an old ID.
    for (const [id, t] of seen) if (now - t > window) seen.delete(id)
    // Now check if this ID is still in the window.
    if (seen.has(deliveryId)) return false
    seen.set(deliveryId, now)
    return true
  }
}

export function loadGithubWebhookSecret(env = process.env, home = process.env.HOME, read = (p) => readFileSync(p, 'utf8')) {
  if (env.GITHUB_WEBHOOK_SECRET) return 'env'
  try {
    const secret = String(read(path.join(home, '.claude', '.github-webhook-secret'))).trim()
    if (secret) {
      env.GITHUB_WEBHOOK_SECRET = secret
      return 'file'
    }
  } catch {
    // missing/unreadable
  }
  return 'none'
}

export async function handleGithubWebhookRequest(req, rawBody, opts = {}) {
  const { secret, allowedRepos = () => [], dedup, onChange, relay } = opts
  const deliveryId = req.headers?.['x-github-delivery']
  const signature = req.headers?.['x-hub-signature-256'] || ''
  const eventType = req.headers?.['x-github-event'] || ''

  if (!secret) return { status: 403, body: { ok: false, error: 'no secret configured' } }
  if (!allowedRepos().length) return { status: 403, body: { ok: false, error: 'no allowed repos' } }
  if (!deliveryId) return { status: 400, body: { ok: false, error: 'missing delivery id' } }
  if (!signature) return { status: 400, body: { ok: false, error: 'missing signature header' } }
  if (!eventType) return { status: 400, body: { ok: false, error: 'missing event header' } }
  if (!WEBHOOK_EVENTS.has(eventType)) return { status: 202, body: { ok: true } } // ignore events we don't handle

  try {
    verifySignature(secret, rawBody, signature)
  } catch (err) {
    return { status: 403, body: { ok: false, error: 'invalid signature' } }
  }

  if (dedup && !dedup(deliveryId)) return { status: 202, body: { ok: true } } // duplicate delivery

  let payload
  try {
    const bodyStr = Buffer.isBuffer(rawBody) ? rawBody.toString('utf8') : rawBody
    payload = JSON.parse(bodyStr)
  } catch {
    return { status: 400, body: { ok: false, error: 'invalid json' } }
  }

  const repo = repoFromPayload(payload)
  if (!repo || !allowedRepos().includes(repo)) {
    return { status: 403, body: { ok: false, error: 'repo not allowed' } }
  }

  if (onChange) {
    try {
      await Promise.resolve(onChange(repo))
    } catch (err) {
      console.error(`[github-webhook] onChange failed for ${repo}:`, err?.message || err)
    }
  }

  if (relay) {
    try {
      await Promise.resolve(relay({ repo, event: eventType, delivery: deliveryId }))
    } catch (err) {
      console.error(`[github-webhook] relay failed for ${repo}:`, err?.message || err)
    }
  }

  return { status: 202, body: { ok: true } }
}

export function cleanRelayMessage(body) {
  if (!body || typeof body !== 'object') return null
  const isValidRepo = (r) => {
    if (typeof r !== 'string') return false
    const parts = r.split('/')
    return parts.length === 2 && parts[0].length > 0 && parts[1].length > 0
  }
  const repo = isValidRepo(body.repo) ? body.repo : null
  const event = body.event && typeof body.event === 'string' && WEBHOOK_EVENTS.has(body.event) ? body.event : null
  if (!repo || !event) return null
  return { repo, event }
}

export const RELAY_SIGNATURE_HEADER = 'x-marvin-relay-signature'

export function signRelay(secret, raw) {
  return `sha256=${createHmac('sha256', secret).update(raw).digest('hex')}`
}

const isLoopback = (ip) => /^(127\.|::1$|::ffff:127\.)/.test(String(ip || ''))

// The relay endpoint: { status, body }, and onChange(repo) only for a signed message from a Tailscale peer (never
// loopback, which on a Funnel host is the public internet) about a board repo. No secret here: refused.
export function handleRelayRequest({ remoteAddress, rawBody, signature }, { secret, allowedRepos, onChange }) {
  if (isLoopback(remoteAddress) || !allowedPeerAddress(remoteAddress)) return { status: 403, body: { ok: false } }
  const raw = Buffer.isBuffer(rawBody) ? rawBody.toString('utf8') : String(rawBody ?? '')
  try {
    if (!secret) throw new Error('no secret')
    verifySignature(secret, raw, signature)
  } catch {
    return { status: 401, body: { ok: false } }
  }
  let parsed
  try { parsed = JSON.parse(raw) } catch { return { status: 400, body: { ok: false } } }
  const msg = cleanRelayMessage(parsed)
  if (!msg || !allowedRepos().includes(msg.repo)) return { status: 400, body: { ok: false } }
  onChange(msg.repo)
  return { status: 200, body: { ok: true } }
}

export function createChangeRelay({ peers = () => [], post, secret = () => process.env.GITHUB_WEBHOOK_SECRET, timeoutMs = 2000 } = {}) {
  return async function relay(message) {
    if (!message || !message.repo || !message.event) return
    const key = typeof secret === 'function' ? secret() : secret
    if (!key) return   // an unsigned message would be refused by every peer
    const list = Array.isArray(peers) ? peers : (typeof peers === 'function' ? peers() : [])
    if (!list || !list.length) return
    const url = '/github-webhook-relay'
    const body = { repo: message.repo, event: message.event }
    const headers = { [RELAY_SIGNATURE_HEADER]: signRelay(key, JSON.stringify(body)) }
    await Promise.allSettled(list.map((peer) => {
      if (!peer || !peer.host) return Promise.resolve()
      return Promise.resolve(post(`http://${peer.host}:7878${url}`, body, { timeoutMs, headers })).catch(() => {})
    }))
  }
}
