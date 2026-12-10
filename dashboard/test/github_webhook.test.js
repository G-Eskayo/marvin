import { describe, it, expect, vi } from 'vitest'
import { createHmac } from 'crypto'
import {
  verifySignature, readRawBody, GITHUB_WEBHOOK_MAX_BODY, WEBHOOK_EVENTS, repoFromPayload,
  createDeliveryDedup, loadGithubWebhookSecret, handleGithubWebhookRequest, cleanRelayMessage, createChangeRelay, signRelay, handleRelayRequest
} from '../webhook-server/github_webhook.js'
import { allowedPeerAddress } from '../webhook-server/merge_stage_relay.js'

describe('verifySignature', () => {
  it('verifies a correct HMAC-SHA256 signature', () => {
    const secret = 'my-secret'
    const payload = '{"action": "opened"}'
    const hash = createHmac('sha256', secret).update(payload).digest('hex')
    const sig = `sha256=${hash}`
    expect(() => verifySignature(secret, payload, sig)).not.toThrow()
  })

  it('rejects a missing signature', () => {
    expect(() => verifySignature('secret', 'body', '')).toThrow('no signature')
  })

  it('rejects a signature with wrong hash', () => {
    expect(() => verifySignature('secret', 'body', 'sha256=wrong')).toThrow('signature mismatch')
  })

  it('rejects a non-sha256 signature format', () => {
    expect(() => verifySignature('secret', 'body', 'sha1=abc')).toThrow('invalid signature format')
  })

  it('compares with crypto.timingSafeEqual, so a === regression is caught (#1572 review)', async () => {
    vi.resetModules()
    const calls = []
    vi.doMock('crypto', async (orig) => {
      const real = await orig()
      return { ...real, timingSafeEqual: (a, b) => { calls.push([a, b]); return real.timingSafeEqual(a, b) } }
    })
    const { verifySignature: verify } = await import('../webhook-server/github_webhook.js')
    const payload = '{"action": "opened"}'
    const hash = createHmac('sha256', 'my-secret').update(payload).digest('hex')
    expect(() => verify('my-secret', payload, `sha256=${hash}`)).not.toThrow()
    expect(() => verify('my-secret', payload, `sha256=${'0'.repeat(64)}`)).toThrow('signature mismatch')
    expect(calls).toHaveLength(2)
    vi.doUnmock('crypto')
    vi.resetModules()
  })
})

describe('readRawBody', () => {
  it('reads the entire request body as a Buffer', async () => {
    const data = '{"hello":"world"}'
    const req = {
      on(event, cb) { if (event === 'data') cb(Buffer.from(data)); else if (event === 'end') cb() },
      destroy() {}
    }
    const body = await readRawBody(req, 1024)
    expect(Buffer.isBuffer(body)).toBe(true)
    expect(body.toString('utf8')).toBe(data)
  })

  it('rejects if body exceeds limit by bytes', async () => {
    const req = {
      on(event, cb) { if (event === 'data') cb(Buffer.from('x'.repeat(1024))); else if (event === 'end') cb() },
      destroy() { this.destroyed = true }
    }
    try {
      await readRawBody(req, 100)
      expect.fail('should reject')
    } catch (err) {
      expect(err.message).toMatch(/too large/i)
    }
  })

  it('handles multiple chunks and counts total bytes', async () => {
    const req = {
      listeners: {},
      on(event, cb) { this.listeners[event] = cb },
      destroy() {},
      simulate() { this.listeners.data?.(Buffer.from('hello')); this.listeners.data?.(Buffer.from(' ')); this.listeners.data?.(Buffer.from('world')); this.listeners.end?.() }
    }
    const promise = readRawBody(req, 1024)
    req.simulate()
    const body = await promise
    expect(Buffer.isBuffer(body)).toBe(true)
    expect(body.toString('utf8')).toBe('hello world')
  })

  it('preserves multi-byte UTF-8 characters split across chunks', async () => {
    const emoji = '🎉' // 4-byte UTF-8 character
    const buf1 = Buffer.from(emoji).slice(0, 2)
    const buf2 = Buffer.from(emoji).slice(2)
    const req = {
      listeners: {},
      on(event, cb) { this.listeners[event] = cb },
      destroy() {},
      simulate() { this.listeners.data?.(buf1); this.listeners.data?.(buf2); this.listeners.end?.() }
    }
    const promise = readRawBody(req, 1024)
    req.simulate()
    const body = await promise
    expect(body.toString('utf8')).toBe(emoji)
  })
})

describe('GITHUB_WEBHOOK_MAX_BODY', () => {
  it('is 1 MB (real payloads < 100 KB; limit prevents memory exhaustion)', () => {
    expect(GITHUB_WEBHOOK_MAX_BODY).toBe(1 * 1024 * 1024)
  })
})

describe('WEBHOOK_EVENTS', () => {
  it('contains the events we listen for', () => {
    expect(WEBHOOK_EVENTS.has('push')).toBe(true)
    expect(WEBHOOK_EVENTS.has('pull_request')).toBe(true)
    expect(WEBHOOK_EVENTS.has('issues')).toBe(true)
    expect(WEBHOOK_EVENTS.has('check_run')).toBe(true)
    expect(WEBHOOK_EVENTS.has('check_suite')).toBe(true)
    expect(WEBHOOK_EVENTS.has('pull_request_review')).toBe(false)
  })
})

describe('repoFromPayload', () => {
  it('extracts the repo from a valid GitHub webhook payload', () => {
    const body = { repository: { full_name: 'owner/repo' }, action: 'opened' }
    expect(repoFromPayload(body)).toBe('owner/repo')
  })

  it('returns null for missing repository', () => {
    expect(repoFromPayload({ action: 'opened' })).toBeNull()
    expect(repoFromPayload(null)).toBeNull()
    expect(repoFromPayload({})).toBeNull()
  })

  it('returns null for non-string full_name', () => {
    expect(repoFromPayload({ repository: { full_name: 123 } })).toBeNull()
  })
})

describe('createDeliveryDedup', () => {
  it('allows a new delivery ID', () => {
    const dedup = createDeliveryDedup()
    expect(dedup('id-1')).toBe(true)
  })

  it('rejects a duplicate delivery ID', () => {
    const dedup = createDeliveryDedup()
    dedup('id-1')
    expect(dedup('id-1')).toBe(false)
  })

  it('stores multiple IDs independently', () => {
    const dedup = createDeliveryDedup()
    expect(dedup('id-1')).toBe(true)
    expect(dedup('id-2')).toBe(true)
    expect(dedup('id-1')).toBe(false)
    expect(dedup('id-2')).toBe(false)
  })

  it('the dedup window is 24 hours by default and expires old entries', async () => {
    // Test with a custom short window so we can verify expiry.
    const shortWindow = 100 // ms
    const dedup = createDeliveryDedup(shortWindow)
    expect(dedup('id-1')).toBe(true)
    expect(dedup('id-1')).toBe(false)
    // After the window expires, the same ID should be accepted again.
    await new Promise(r => setTimeout(r, shortWindow + 10))
    expect(dedup('id-1')).toBe(true)
  })
})

describe('loadGithubWebhookSecret', () => {
  it('uses the env var if already set', () => {
    const result = loadGithubWebhookSecret({ GITHUB_WEBHOOK_SECRET: 'from-env' })
    expect(result).toBe('env')
  })

  it('reads from ~/.claude/.github-webhook-secret if not in env', () => {
    const read = (p) => {
      if (p.includes('.github-webhook-secret')) return 'from-file'
      throw new Error()
    }
    const result = loadGithubWebhookSecret({}, '/home/user', read)
    expect(result).toBe('file')
  })

  it('returns none if neither source has the secret', () => {
    const result = loadGithubWebhookSecret({}, '/home/user', () => { throw new Error() })
    expect(result).toBe('none')
  })

  it('sets env.GITHUB_WEBHOOK_SECRET from the file', () => {
    const env = {}
    const read = (p) => 'secret-from-file\n'
    loadGithubWebhookSecret(env, '/home/user', read)
    expect(env.GITHUB_WEBHOOK_SECRET).toBe('secret-from-file')
  })
})

describe('handleGithubWebhookRequest', () => {
  const makeReq = (headers = {}) => ({ headers })
  const payload = { repository: { full_name: 'owner/repo' }, action: 'opened' }
  const rawBody = JSON.stringify(payload)
  const secret = 'test-secret'
  const sig = `sha256=${createHmac('sha256', secret).update(rawBody).digest('hex')}`
  const defaultHeaders = { 'x-github-delivery': 'default-id' }

  it('requires x-github-delivery header (prevents spending quota on requests without it)', async () => {
    const req = makeReq({ 'x-github-event': 'push', 'x-hub-signature-256': sig })
    const { status, body } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(400)
    expect(body.error).toContain('delivery')
  })

  it('requires x-hub-signature-256 header (prevents spending quota on requests without it)', async () => {
    const req = makeReq({ ...defaultHeaders, 'x-github-event': 'push' })
    const { status, body } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(400)
    expect(body.error).toContain('signature')
  })

  it('requires x-github-event header (prevents spending quota on requests without it)', async () => {
    const req = makeReq({ ...defaultHeaders, 'x-hub-signature-256': sig })
    const { status, body } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(400)
    expect(body.error).toContain('event')
  })

  it('refuses if no secret is configured', async () => {
    const { status, body } = await handleGithubWebhookRequest(makeReq(), rawBody, { secret: null })
    expect(status).toBe(403)
  })

  it('refuses if no allowed repos are configured', async () => {
    const { status } = await handleGithubWebhookRequest(makeReq(), rawBody, { secret, allowedRepos: () => [] })
    expect(status).toBe(403)
  })

  it('ignores unhandled event types with 202', async () => {
    const req = makeReq({ ...defaultHeaders, 'x-github-event': 'pull_request_review', 'x-hub-signature-256': sig })
    const { status } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(202)
  })

  it('rejects invalid signatures', async () => {
    const req = makeReq({ ...defaultHeaders, 'x-github-event': 'push', 'x-hub-signature-256': 'sha256=wrong' })
    const { status } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(403)
  })

  it('rejects duplicate deliveries', async () => {
    const req = makeReq({ 'x-github-event': 'push', 'x-hub-signature-256': sig, 'x-github-delivery': 'id-1' })
    const dedup = createDeliveryDedup()
    dedup('id-1') // mark as seen
    const { status } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'], dedup })
    expect(status).toBe(202)
  })

  it('rejects invalid JSON payload', async () => {
    const badJson = 'not valid json'
    const badSig = `sha256=${createHmac('sha256', secret).update(badJson).digest('hex')}`
    const req = makeReq({ 'x-github-event': 'push', 'x-hub-signature-256': badSig, 'x-github-delivery': 'id-1' })
    const { status, body: respBody } = await handleGithubWebhookRequest(req, badJson, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(400)
    expect(respBody.error).toBe('invalid json')
  })

  it('returns 400 for missing delivery ID', async () => {
    const req = makeReq({ 'x-github-event': 'push', 'x-hub-signature-256': sig })
    const { status } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'] })
    expect(status).toBe(400)
  })

  it('rejects repos not in allowedRepos', async () => {
    const req = makeReq({ ...defaultHeaders, 'x-github-event': 'push', 'x-hub-signature-256': sig })
    const { status } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['other/repo'] })
    expect(status).toBe(403)
  })

  it('calls onChange with the repo', async () => {
    const changes = []
    const req = makeReq({ ...defaultHeaders, 'x-github-event': 'push', 'x-hub-signature-256': sig })
    await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'], onChange: (r) => changes.push(r) })
    expect(changes).toContain('owner/repo')
  })

  it('calls relay with repo and event', async () => {
    const relays = []
    const req = makeReq({ ...defaultHeaders, 'x-github-event': 'pull_request', 'x-hub-signature-256': sig })
    await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'], relay: (m) => relays.push(m) })
    expect(relays).toHaveLength(1)
    expect(relays[0].repo).toBe('owner/repo')
    expect(relays[0].event).toBe('pull_request')
  })

  it('succeeds with 202 for a valid, allowed, unseen delivery', async () => {
    const req = makeReq({ 'x-github-event': 'push', 'x-hub-signature-256': sig, 'x-github-delivery': 'new-id' })
    const { status, body } = await handleGithubWebhookRequest(req, rawBody, { secret, allowedRepos: () => ['owner/repo'], dedup: createDeliveryDedup() })
    expect(status).toBe(202)
    expect(body.ok).toBe(true)
  })
})

describe('cleanRelayMessage', () => {
  it('passes a valid relay message', () => {
    const msg = { repo: 'owner/repo', event: 'push' }
    expect(cleanRelayMessage(msg)).toEqual(msg)
  })

  it('rejects null or non-object', () => {
    expect(cleanRelayMessage(null)).toBeNull()
    expect(cleanRelayMessage('string')).toBeNull()
  })

  it('rejects missing or invalid repo', () => {
    expect(cleanRelayMessage({ event: 'push' })).toBeNull()
    expect(cleanRelayMessage({ repo: 'invalid', event: 'push' })).toBeNull()
    expect(cleanRelayMessage({ repo: 123, event: 'push' })).toBeNull()
  })

  it('rejects invalid event type', () => {
    expect(cleanRelayMessage({ repo: 'owner/repo', event: 'invalid' })).toBeNull()
    expect(cleanRelayMessage({ repo: 'owner/repo' })).toBeNull()
  })
})

describe('createChangeRelay', () => {
  it('posts to each peer', async () => {
    const posts = []
    const relay = createChangeRelay({
      secret: 'k',
      peers: [{ host: 'peer1' }, { host: 'peer2' }],
      post: (url, body) => { posts.push({ url, body }); return Promise.resolve() }
    })
    await relay({ repo: 'owner/repo', event: 'push' })
    expect(posts).toHaveLength(2)
    expect(posts[0].body.repo).toBe('owner/repo')
  })

  it('handles post failures gracefully', async () => {
    const relay = createChangeRelay({
      secret: 'k',
      peers: [{ host: 'peer1' }],
      post: () => Promise.reject(new Error('down'))
    })
    await expect(relay({ repo: 'owner/repo', event: 'push' })).resolves.toBeUndefined()
  })

  it('handles dynamic peer list', async () => {
    const posts = []
    let peerCount = 1
    const relay = createChangeRelay({
      secret: 'k',
      peers: () => Array.from({ length: peerCount }, (_, i) => ({ host: `peer${i}` })),
      post: (url, body) => { posts.push(url); return Promise.resolve() }
    })
    await relay({ repo: 'owner/repo', event: 'push' })
    expect(posts).toHaveLength(1)
    peerCount = 2
    await relay({ repo: 'owner/repo', event: 'push' })
    expect(posts).toHaveLength(3)
  })

  it('ignores invalid messages', async () => {
    const posts = []
    const relay = createChangeRelay({
      secret: 'k',
      peers: [{ host: 'peer1' }],
      post: (url, body) => { posts.push(body); return Promise.resolve() }
    })
    await relay(null)
    await relay({ repo: 'owner/repo' })
    expect(posts).toHaveLength(0)
  })
})

describe('/github-webhook-relay endpoint (tests 25-26)', () => {
  it('cleanRelayMessage accepts and validates relay messages', () => {
    const valid = { repo: 'owner/repo', event: 'push' }
    expect(cleanRelayMessage(valid)).toEqual(valid)

    const invalid = [
      { repo: 'owner/repo', event: 'invalid_event' },
      { repo: '', event: 'push' },
      { repo: 'noslash', event: 'push' },
      { event: 'push' },
      null,
      {}
    ]
    invalid.forEach(msg => {
      expect(cleanRelayMessage(msg)).toBeNull()
    })
  })

  it('cleanRelayMessage rejects repos without a slash', () => {
    expect(cleanRelayMessage({ repo: 'invalid', event: 'push' })).toBeNull()
    expect(cleanRelayMessage({ repo: 'owner/', event: 'push' })).toBeNull()
    expect(cleanRelayMessage({ repo: '/repo', event: 'push' })).toBeNull()
    expect(cleanRelayMessage({ repo: 'owner/repo', event: 'push' })).toEqual({ repo: 'owner/repo', event: 'push' })
  })
})

describe('/github-webhook-relay: handleRelayRequest, the code index.js runs (#1572 review)', () => {
  const SECRET = 's3cret'
  const msg = { repo: 'owner/allowed', event: 'push' }
  const raw = JSON.stringify(msg)
  const call = (over = {}) => {
    const onChange = vi.fn()
    const req = { remoteAddress: '100.64.0.7', rawBody: raw, signature: signRelay(SECRET, raw), ...over.req }
    const out = handleRelayRequest(req, { secret: SECRET, allowedRepos: () => ['owner/allowed'], onChange, ...over.opts })
    return { out, onChange }
  }

  it('a signed message from a Tailscale peer for a board repo: 200 and onChange(repo)', () => {
    const { out, onChange } = call()
    expect(out.status).toBe(200)
    expect(onChange).toHaveBeenCalledWith('owner/allowed')
  })

  it.each([
    ['127.0.0.1'], ['::1'], ['::ffff:127.0.0.1']
  ])('loopback (%s) is refused even when signed: Funnel delivers the public internet from loopback', (ip) => {
    const { out, onChange } = call({ req: { remoteAddress: ip } })
    expect(out.status).toBe(403)
    expect(onChange).not.toHaveBeenCalled()
  })

  it.each([
    ['no signature', { signature: undefined }],
    ['a wrong signature', { signature: signRelay('other', raw) }],
    ['a body changed after signing', { rawBody: JSON.stringify({ repo: 'owner/allowed', event: 'issues' }) }]
  ])('%s: 401, nothing triggered', (_, req) => {
    const { out, onChange } = call({ req })
    expect(out.status).toBe(401)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('no shared secret on this machine: refused (fails closed)', () => {
    const { out, onChange } = call({ opts: { secret: undefined } })
    expect(out.status).toBe(401)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('a non-Tailscale address: 403', () => {
    expect(call({ req: { remoteAddress: '8.8.8.8' } }).out.status).toBe(403)
  })

  it('a signed message for a repo not on the board, or an unknown event: 400', () => {
    const other = JSON.stringify({ repo: 'someone/else', event: 'push' })
    expect(call({ req: { rawBody: other, signature: signRelay(SECRET, other) } }).out.status).toBe(400)
    const junk = JSON.stringify({ repo: 'owner/allowed', event: 'nope' })
    expect(call({ req: { rawBody: junk, signature: signRelay(SECRET, junk) } }).out.status).toBe(400)
    const notJson = 'not json'
    expect(call({ req: { rawBody: notJson, signature: signRelay(SECRET, notJson) } }).out.status).toBe(400)
  })

  it('createChangeRelay signs what it posts, and the receiver accepts it', async () => {
    const posts = []
    const relay = createChangeRelay({ peers: [{ host: '100.64.0.9' }], secret: () => SECRET,
      post: (url, body, opts) => { posts.push({ url, body, opts }); return Promise.resolve() } })
    await relay({ repo: 'owner/allowed', event: 'push' })
    const [{ body, opts }] = posts
    const out = handleRelayRequest({ remoteAddress: '100.64.0.9', rawBody: JSON.stringify(body), signature: opts.headers['x-marvin-relay-signature'] },
      { secret: SECRET, allowedRepos: () => ['owner/allowed'], onChange: () => {} })
    expect(out.status).toBe(200)
  })

  it('createChangeRelay with no secret sends nothing (a peer would refuse it)', async () => {
    const post = vi.fn()
    await createChangeRelay({ peers: [{ host: '100.64.0.9' }], secret: () => undefined, post })({ repo: 'o/r', event: 'push' })
    expect(post).not.toHaveBeenCalled()
  })
})
