import { describe, it, expect, afterEach } from 'vitest'
import { createVoiceLocalServer, LOCAL_HOST } from '../mobile-backend/voice_local.js'

let server
afterEach(() => new Promise((resolve) => (server ? server.close(() => resolve()) : resolve())))

function listen(router) {
  server = createVoiceLocalServer({ router })
  return new Promise((resolve) => server.listen(0, LOCAL_HOST, () => resolve(server.address().port)))
}

describe('voice_local', () => {
  it('binds to loopback only', () => {
    expect(LOCAL_HOST).toBe('127.0.0.1')
  })

  it('passes /voice to the voice router', async () => {
    const seen = []
    const port = await listen(async (req, res) => {
      if (req.url !== '/voice') return false
      seen.push(req.method)
      res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: true, data: { speech: 'Hi.' } }))
      return true
    })
    const r = await fetch(`http://${LOCAL_HOST}:${port}/voice`, { method: 'POST', body: '{"text":"hi","source":"dot"}' })
    expect(await r.json()).toEqual({ ok: true, data: { speech: 'Hi.' } })
    expect(seen).toEqual(['POST'])
  })

  it('serves nothing else: the dashboard API is not reachable through it', async () => {
    const port = await listen(async () => false)
    for (const p of ['/status', '/activity', '/thread', '/pending-actions']) {
      const r = await fetch(`http://${LOCAL_HOST}:${port}${p}`)
      expect(r.status).toBe(404)
    }
  })

  it('a router that throws becomes a 500, not a dropped connection', async () => {
    const port = await listen(async () => { throw new Error('boom') })
    const r = await fetch(`http://${LOCAL_HOST}:${port}/voice`, { method: 'POST', body: '{}' })
    expect(r.status).toBe(500)
    expect(await r.json()).toEqual({ ok: false, error: 'internal' })
  })
})
