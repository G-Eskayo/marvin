import { describe, it, expect, vi, afterEach } from 'vitest'
import { createDeliverServer, startDeliverServer } from '../mobile-backend/deliver_api.js'

let server

afterEach(() => {
  server?.close()
  server = null
})

function listen(srv) {
  return new Promise((resolve) => {
    srv.listen(0, '127.0.0.1', () => resolve(srv.address().port))
  })
}

describe('createDeliverServer', () => {
  it('requires onDeliver callback', () => {
    expect(() => createDeliverServer()).toThrow('onDeliver callback is required')
    expect(() => createDeliverServer(null)).toThrow()
    expect(() => createDeliverServer('not a function')).toThrow()
  })

  it('handles POST /deliver with valid payload', async () => {
    const onDeliver = vi.fn(() => Promise.resolve({ sent: 1, failed: 0 }))
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const res = await fetch(`http://127.0.0.1:${port}/deliver`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'Test', body: 'Body' })
    })

    expect(res.status).toBe(200)
    expect(onDeliver).toHaveBeenCalledWith({ title: 'Test', body: 'Body', collapseId: undefined }, undefined)

    const data = await res.json()
    expect(data.ok).toBe(true)
    expect(data.data.sent).toBe(1)
  })

  it('rejects POST /deliver without title or body', async () => {
    const onDeliver = vi.fn()
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const res = await fetch(`http://127.0.0.1:${port}/deliver`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'Test' })
    })

    expect(res.status).toBe(400)
    expect(onDeliver).not.toHaveBeenCalled()

    const data = await res.json()
    expect(data.error).toContain('title and body are required')
  })

  it('rejects invalid JSON', async () => {
    const onDeliver = vi.fn()
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const res = await fetch(`http://127.0.0.1:${port}/deliver`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: 'not valid json'
    })

    expect(res.status).toBe(400)
    expect(onDeliver).not.toHaveBeenCalled()
  })

  it('rejects oversized payloads', async () => {
    const onDeliver = vi.fn()
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const bigPayload = JSON.stringify({
      title: 'Test',
      body: 'x'.repeat(2 * 1024 * 1024)
    })

    const res = await fetch(`http://127.0.0.1:${port}/deliver`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: bigPayload
    })

    expect(res.status).toBe(413)
    expect(onDeliver).not.toHaveBeenCalled()
  })

  it('returns 400 when onDeliver sends nothing (sent === 0)', async () => {
    const onDeliver = vi.fn(() => Promise.resolve({ sent: 0, failed: 2, deduplicated: true }))
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const res = await fetch(`http://127.0.0.1:${port}/deliver`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'Test', body: 'Body' })
    })

    expect(res.status).toBe(400)
    const data = await res.json()
    expect(data.ok).toBe(false)
    expect(data.error).toContain('No tokens reached')
    expect(data.data.sent).toBe(0)
  })

  it('catches onDeliver errors and returns them', async () => {
    const onDeliver = vi.fn(() => Promise.reject(new Error('APNS connection failed')))
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const res = await fetch(`http://127.0.0.1:${port}/deliver`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: 'Test', body: 'Body' })
    })

    expect(res.status).toBe(400)
    const data = await res.json()
    expect(data.ok).toBe(false)
    expect(data.error).toContain('APNS connection failed')
  })

  it('returns 404 for unmatched routes', async () => {
    const onDeliver = vi.fn()
    server = createDeliverServer(onDeliver)
    const port = await listen(server)

    const res = await fetch(`http://127.0.0.1:${port}/unknown`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    })

    expect(res.status).toBe(404)
    expect(onDeliver).not.toHaveBeenCalled()
  })
})

describe('startDeliverServer', () => {
  it('starts server on specified port and host', async () => {
    const onDeliver = vi.fn(() => Promise.resolve({ sent: 1 }))
    server = await startDeliverServer(onDeliver, { port: 0, host: '127.0.0.1' })

    expect(server).toBeDefined()
    expect(server.listening).toBe(true)
  })

  it('handles EADDRINUSE gracefully', async () => {
    const onDeliver = vi.fn()

    // Start one server on a specific port
    const server1 = await startDeliverServer(onDeliver, { port: 0, host: '127.0.0.1' })
    const port = server1.address().port

    // Try to start another on the same port - should return null
    const server2 = await startDeliverServer(onDeliver, { port, host: '127.0.0.1' })

    expect(server2).toBeNull()

    server1?.close()
  })

  it('accepts log callback', async () => {
    const logs = []
    const onDeliver = vi.fn()

    server = await startDeliverServer(onDeliver, {
      port: 0,
      host: '127.0.0.1',
      log: (msg) => logs.push(msg)
    })

    expect(logs).toHaveLength(1)
    expect(logs[0]).toContain('Deliver server listening on')
  })
})
