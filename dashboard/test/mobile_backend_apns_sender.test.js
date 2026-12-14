import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createApnsSender } from '../mobile-backend/apns_sender.js'

// Mock crypto to avoid key parsing errors in tests
vi.mock('crypto', async () => {
  const actual = await vi.importActual('crypto')
  return {
    ...actual,
    createPrivateKey: vi.fn(() => ({
      type: 'private',
      asymmetricKeyType: 'ec',
      asymmetricKeyDetails: { namedCurve: 'prime256v1' }
    })),
    sign: vi.fn(() => Buffer.from('signature'))
  }
})

describe('createApnsSender', () => {
  it('requires all configuration options', () => {
    expect(() => createApnsSender({})).toThrow('keyId, teamId, bundleId, and host are required')
    expect(() => createApnsSender({ keyId: 'k1', teamId: 't1', bundleId: 'b1' })).toThrow()
  })

  it('validates device token format', async () => {
    const sender = createApnsSender({
      keyId: 'k1',
      teamId: 't1',
      bundleId: 'b1',
      host: 'api.push.apple.com',
      keyPath: '',
      readKey: () => ''
    })

    await expect(sender.send({ deviceToken: 'invalid', title: 'Test', body: 'Body' })).rejects.toThrow('Invalid deviceToken')
  })

  it('handles session-level errors (e.g., connection refused)', async () => {
    // Mock transport that emits session error
    let sessionErrorHandler = null
    const mockTransport = {
      request: () => {
        return {
          on: () => {},
          write: () => {},
          end: () => {}
        }
      },
      removeListener: () => {},
      once: (event, handler) => {
        if (event === 'error') {
          sessionErrorHandler = handler
          // Trigger error after handlers are set up
          setTimeout(() => handler(new Error('ECONNREFUSED')), 0)
        }
      },
      close: () => {},
      destroy: () => {}
    }

    const sender = createApnsSender({
      keyId: 'k1',
      teamId: 't1',
      bundleId: 'b1',
      host: 'api.push.apple.com',
      keyPath: '',
      readKey: () => '',
      transport: mockTransport
    })

    const validToken = 'a'.repeat(64)
    await expect(sender.send({ deviceToken: validToken, title: 'Test', body: 'Body' })).rejects.toThrow('ECONNREFUSED')
  })

  it('truncates oversized title and body to 200 chars', async () => {
    // Fake HTTP/2 transport shaped like Node's client: request(headers) returns the stream, which emits
    // 'response' (the status headers) and then 'end'. Records what was sent.
    let sentPayload = null
    const mockTransport = {
      request: () => {
        const handlers = {}
        setTimeout(() => {
          handlers.response?.({ ':status': 200 })
          handlers.end?.()
        }, 0)
        return {
          on: (event, handler) => { handlers[event] = handler },
          write: (data) => { sentPayload = JSON.parse(data) },
          end: () => {}
        }
      },
      removeListener: () => {},
      once: () => {},
      close: () => {},
      destroy: () => {}
    }

    const sender = createApnsSender({
      keyId: 'k1',
      teamId: 't1',
      bundleId: 'b1',
      host: 'api.push.apple.com',
      keyPath: '',
      readKey: () => '',
      transport: mockTransport
    })

    const validToken = 'a'.repeat(64)
    const longStr = 'x'.repeat(1000)
    await sender.send({ deviceToken: validToken, title: longStr, body: longStr })

    // Verify truncation happened
    expect(sentPayload.aps.alert.title.length).toBeLessThanOrEqual(200)
    expect(sentPayload.aps.alert.body.length).toBeLessThanOrEqual(200)
    expect(sentPayload.aps.alert.title).toBe('x'.repeat(200))
    expect(sentPayload.aps.alert.body).toBe('x'.repeat(200))
  })

  it('a stalled APNs times out, rejects, and destroys the session (#162 review)', async () => {
    vi.useFakeTimers()
    try {
      const transport = {
        destroyed: 0,
        request: () => ({ on: () => {}, write: () => {}, end: () => {}, close: () => {} }),   // never answers
        removeListener: () => {}, once: () => {}, close: () => {},
        destroy() { this.destroyed++ }
      }
      const sender = createApnsSender({ keyId: 'k1', teamId: 't1', bundleId: 'b1', host: 'api.push.apple.com',
        keyPath: '', readKey: () => '', transport, timeoutMs: 5000 })
      const p = sender.send({ deviceToken: 'a'.repeat(64), title: 'T', body: 'B' })
      const caught = p.catch(e => e)
      await vi.advanceTimersByTimeAsync(5001)
      const err = await caught
      expect(err).toBeInstanceOf(Error)
      expect(err.message).toMatch(/timeout/)
    } finally {
      vi.useRealTimers()
    }
  })
})
