import { describe, it, expect } from 'vitest'
import { peerActivityRoute } from '../webhook-server/peer_activity_route.js'

// Test cases: 3 (GET route), 8 (backfill), 14 (read operation)
// Mock Node response object
const mockResponse = () => {
  const res = {
    writeHead: function(status, headers) {
      this.status = status
      this.headers = headers
      return this
    },
    end: function(body) {
      this.body = body
      return this
    },
    statusCode: 200,
    getBody: function() {
      try { return JSON.parse(this.body) } catch { return this.body }
    }
  }
  return res
}

describe('Case 3: GET /peer-activity with query params', () => {
  it('responds to /peer-activity?since=...&machine=...&kind=...', () => {
    const req = { method: 'GET', url: '/peer-activity?since=2026-01-01T00:00:00Z&machine=mac-mini-1&kind=ticket_stage', socket: { remoteAddress: '127.0.0.1' } }
    const res = mockResponse()
    const handled = peerActivityRoute(req, res)
    expect(handled).toBe(true)
    // Should return a list of matching events
    expect(res.status).toBe(200)
  })

  it('rejects requests from untrusted addresses', () => {
    const req = { method: 'GET', url: '/peer-activity', socket: { remoteAddress: '192.168.1.1' } }
    const res = mockResponse()
    const handled = peerActivityRoute(req, res)
    expect(handled).toBe(true)
    expect(res.status).toBe(403)
    expect(res.getBody().error).toBe('forbidden')
  })

  it('allows loopback and Tailscale addresses', () => {
    for (const ip of ['127.0.0.1', '::1', '100.65.1.1']) {
      const req = { method: 'GET', url: '/peer-activity', socket: { remoteAddress: ip } }
      const res = mockResponse()
      const handled = peerActivityRoute(req, res)
      expect(handled).toBe(true)
      expect(res.status).toBe(200)  // always returns 200 with filtered events (empty list if none exist)
    }
  })

  it('rejects non-GET requests', () => {
    const req = { method: 'POST', url: '/peer-activity', socket: { remoteAddress: '127.0.0.1' } }
    const res = mockResponse()
    const handled = peerActivityRoute(req, res)
    expect(handled).toBe(true)
    expect(res.status).toBe(405)
  })
})

describe('Case 8: gap-triggered backfill', () => {
  it('returns events since a given timestamp for the requested machine and kind', () => {
    // This is handled by the data layer: route just filters
    const events = [
      { kind: 'ticket_stage', machine: 'mac-mini-1', payload: { ticket: 1 }, at: '2026-01-01T12:00:00Z' },
      { kind: 'ticket_stage', machine: 'mac-mini-1', payload: { ticket: 2 }, at: '2026-01-01T12:05:00Z' },
      { kind: 'job_step', machine: 'mac-mini-1', payload: { job: 'refresh' }, at: '2026-01-01T12:10:00Z' },
    ]
    const req = { method: 'GET', url: '/peer-activity?since=2026-01-01T12:02:00Z&machine=mac-mini-1&kind=ticket_stage', socket: { remoteAddress: '127.0.0.1' } }
    const res = mockResponse()
    const handled = peerActivityRoute(req, res, { events })
    expect(handled).toBe(true)
    expect(res.status).toBe(200)
    const result = res.getBody()
    expect(result).toEqual([{ kind: 'ticket_stage', machine: 'mac-mini-1', payload: { ticket: 2 }, at: '2026-01-01T12:05:00Z' }])
  })
})

describe('Case 14: read-only GET operation', () => {
  it('never modifies any state', () => {
    const req = { method: 'GET', url: '/peer-activity', socket: { remoteAddress: '127.0.0.1' } }
    const res = mockResponse()
    // Should not throw or modify anything
    expect(() => peerActivityRoute(req, res)).not.toThrow()
  })
})
