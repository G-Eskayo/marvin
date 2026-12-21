import { describe, it, expect, vi, afterEach } from 'vitest'
import http2 from 'http2'
import { generateKeyPairSync } from 'crypto'
import { createApnsSender } from '../mobile-backend/apns_sender.js'

// The other APNs test file mocks crypto and hands send() a fake transport that calls a request callback by hand.
// These tests use a real P-256 key and a real HTTP/2 session, so they catch what that mock cannot:
// the provider-token cache limits Apple enforces, and the shape of Node's real http2 client API.
const KEY = generateKeyPairSync('ec', { namedCurve: 'prime256v1' }).privateKey.export({ type: 'pkcs8', format: 'pem' })
const DEVICE = 'a'.repeat(64)
const base = (extra = {}) => ({ keyId: 'k1', teamId: 't1', bundleId: 'b1', host: 'api.push.apple.com', keyPath: 'k.p8', ...extra })

// A local HTTP/2 server standing in for APNs: records each request's authorization header and answers with `status`.
async function fakeApns(status = 200, body = '') {
  const seen = []
  const server = http2.createServer()
  server.on('stream', (stream, headers) => {
    let data = ''
    stream.on('data', (c) => { data += c })
    stream.on('end', () => {
      seen.push({ auth: headers.authorization, path: headers[':path'], payload: data })
      stream.respond({ ':status': status, 'content-type': 'application/json' })
      stream.end(body)
    })
  })
  await new Promise((r) => server.listen(0, '127.0.0.1', r))
  const url = `http://127.0.0.1:${server.address().port}`
  return { seen, url, close: () => new Promise((r) => server.close(r)) }
}

const decode = (jwt) => JSON.parse(Buffer.from(jwt.split('.')[1], 'base64url').toString())

describe('APNs sender against a real HTTP/2 session', () => {
  let apns, session
  afterEach(async () => {
    vi.useRealTimers()
    session?.destroy()
    await apns?.close()
  })

  it('a 200 from APNs resolves "sent" (the real client has no request callback)', async () => {
    apns = await fakeApns(200)
    session = http2.connect(apns.url)
    const sender = createApnsSender(base({ readKey: () => KEY, transport: session, timeoutMs: 2000 }))
    await expect(sender.send({ deviceToken: DEVICE, title: 'T', body: 'B' })).resolves.toBe('sent')
    expect(apns.seen).toHaveLength(1)
    expect(apns.seen[0].path).toBe(`/3/device/${DEVICE}`)
    expect(JSON.parse(apns.seen[0].payload).aps.alert).toEqual({ title: 'T', body: 'B' })
  })

  it('a refusal from APNs rejects with its status and reason, not a timeout', async () => {
    apns = await fakeApns(400, JSON.stringify({ reason: 'BadDeviceToken' }))
    session = http2.connect(apns.url)
    const sender = createApnsSender(base({ readKey: () => KEY, transport: session, timeoutMs: 2000 }))
    await expect(sender.send({ deviceToken: DEVICE, title: 'T', body: 'B' })).rejects.toThrow('APNS error (400): BadDeviceToken')
  })
})

describe('APNs provider-token cache', () => {
  let apns, session
  afterEach(async () => {
    vi.useRealTimers()
    session?.destroy()
    await apns?.close()
  })

  async function tokensAt(minutes) {
    apns = await fakeApns(200)
    session = http2.connect(apns.url)
    const readKey = vi.fn(() => KEY)
    const sender = createApnsSender(base({ readKey, transport: session, timeoutMs: 2000 }))
    const start = Date.UTC(2026, 11, 14, 0, 0, 0)
    vi.useFakeTimers({ toFake: ['Date'] })
    for (const m of minutes) {
      vi.setSystemTime(start + m * 60_000)
      await sender.send({ deviceToken: DEVICE, title: 'T', body: 'B' })
    }
    return { tokens: apns.seen.map((s) => s.auth.replace(/^bearer /, '')), readKey, start }
  }

  it('reuses one token inside 20 minutes: Apple refuses refreshes more often (TooManyProviderTokenUpdates)', async () => {
    const { tokens, readKey } = await tokensAt([0, 1, 10, 19.9])
    expect(new Set(tokens).size).toBe(1)
    expect(readKey).toHaveBeenCalledTimes(1)
  })

  it('never sends a token close to an hour old: Apple rejects them (ExpiredProviderToken)', async () => {
    const { tokens, start } = await tokensAt([0, 55, 59.9])
    for (const [i, m] of [0, 55, 59.9].entries()) {
      const ageMin = (start / 1000 + m * 60 - decode(tokens[i]).iat) / 60
      expect(ageMin).toBeLessThan(55)
    }
  })

  it('a refreshed token carries the team id and a fresh iat', async () => {
    const { tokens, start } = await tokensAt([0, 56])
    expect(tokens[0]).not.toBe(tokens[1])
    expect(decode(tokens[1])).toMatchObject({ iss: 't1', iat: Math.floor(start / 1000) + 56 * 60 })
  })
})
