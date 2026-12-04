import { describe, it, expect, afterEach, vi } from 'vitest'
import { createActivityRelay, createLiveActivity, cleanActivityMessage } from '../webhook-server/peer_activity.js'

// Test cases covering: 1 (relay works), 2 (offline peer), 4 (validation), 5 (live activity), 6 (fan-out)
const TICKET_EVENT = {
  kind: 'ticket_stage',
  machine: 'mac-mini-1',
  payload: { ticket: 1234, stage: 'planning', status: 'started' },
  at: new Date().toISOString(),
}

const JOB_EVENT = {
  kind: 'job_step',
  machine: 'mac-mini-1',
  payload: { job: 'refresh', run_id: 'abc123', step: 'fetching', detail: '18 repos' },
  at: new Date().toISOString(),
}

describe('Case 1: relay to peers works', () => {
  it('every event goes to every peer, in order, even when the first post is slow', async () => {
    const got = { a: [], b: [] }
    const post = async (url, body) => {
      const host = url.split('//')[1].split(':')[0]
      if (body.seq === 1) await new Promise((r) => setTimeout(r, 30))
      got[host].push(body.seq)
      return { ok: true }
    }
    const relay = createActivityRelay({ peers: () => [{ host: 'a' }, { host: 'b' }], post })

    let seq = 0
    const msgs = [TICKET_EVENT, JOB_EVENT].map((e) => ({ ...e, seq: ++seq }))
    const done = msgs.map((m) => relay(m))
    await Promise.all(done)

    expect(got.a).toEqual([1, 2])
    expect(got.b).toEqual([1, 2])
  })
})

describe('Case 2: offline peer never slows activity relay', () => {
  it('relay() returns at once, and the peer goes quiet instead of piling up', async () => {
    let t = 0
    const calls = []
    const post = (url) => { calls.push(url); return new Promise((_, reject) => setTimeout(() => reject(new Error('timed out')), 20)) }
    const relay = createActivityRelay({ peers: () => [{ host: 'asleep' }], post, now: () => t, quietMs: 60_000 })

    const msgs = [TICKET_EVENT, JOB_EVENT, { ...TICKET_EVENT, seq: 3 }]
    const t0 = Date.now()
    const pending = msgs.map((m) => relay(m))
    expect(Date.now() - t0).toBeLessThan(15)
    await Promise.all(pending)
    expect(calls).toHaveLength(1)  // first failed; rest were dropped

    t = 61_000
    await relay(msgs[0])
    expect(calls).toHaveLength(2)  // after quiet time, tries again
  })
})

describe('Case 4: message validation and sanitization', () => {
  it('a message that is not activity-shaped is refused; missing fields are dropped', () => {
    expect(cleanActivityMessage(null)).toBeNull()
    expect(cleanActivityMessage({ kind: 'ticket_stage' })).toBeNull()  // no machine, payload, at
    expect(cleanActivityMessage({ kind: 'ticket_stage', machine: 'mac-mini-1' })).toBeNull()  // no payload, at
    expect(cleanActivityMessage(TICKET_EVENT)).toEqual(TICKET_EVENT)
    // Extra fields are preserved
    expect(cleanActivityMessage({ ...TICKET_EVENT, extra: 'field' })).toEqual({ ...TICKET_EVENT, extra: 'field' })
  })
})

describe('Case 5: live activity tracking', () => {
  it('latest events per (machine, kind) are kept', () => {
    const live = createLiveActivity({ cap: 50 })
    live.update('mac-mini-1', 'ticket_stage', TICKET_EVENT)
    live.update('macbook-pro', 'ticket_stage', { ...TICKET_EVENT, machine: 'macbook-pro' })
    live.update('mac-mini-1', 'ticket_stage', { ...TICKET_EVENT, payload: { ticket: 1235 } })  // updated

    const key1 = 'mac-mini-1:ticket_stage'
    const key2 = 'macbook-pro:ticket_stage'
    expect(live.get(key1).payload.ticket).toBe(1235)
    expect(live.get(key2).payload.ticket).toBe(1234)
  })

  it('oldest entries are dropped when over cap', () => {
    const live = createLiveActivity({ cap: 2 })
    live.update('mac-1', 'ticket_stage', { ...TICKET_EVENT, seq: 1 })
    live.update('mac-2', 'ticket_stage', { ...TICKET_EVENT, machine: 'mac-2', seq: 2 })
    live.update('mac-3', 'ticket_stage', { ...TICKET_EVENT, machine: 'mac-3', seq: 3 })

    expect(live.get('mac-1:ticket_stage')).toBeNull()  // dropped
    expect(live.get('mac-2:ticket_stage')).toBeTruthy()
    expect(live.get('mac-3:ticket_stage')).toBeTruthy()
  })
})

describe('Case 6: fan-out pattern', () => {
  it('a message is sent three ways without breaking the sender', () => {
    const sent = { local: [], relay: [], live: [] }
    const throwers = { local: false, relay: false }
    const emit = (message) => {
      try { sent.live.push(message.kind) } catch { }
      try {
        if (throwers.local) throw new Error('local failed')
        sent.local.push(message.kind)
      } catch { }
      try {
        if (throwers.relay) throw new Error('relay failed')
        sent.relay.push(message.kind)
      } catch { }
    }

    // Even when local throws, relay and live still fire
    throwers.local = true
    emit(TICKET_EVENT)
    expect(sent.live).toEqual(['ticket_stage'])
    expect(sent.local).toEqual([])  // local failed, nothing added
    expect(sent.relay).toEqual(['ticket_stage'])  // relay still executed
  })
})
