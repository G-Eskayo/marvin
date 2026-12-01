// Cross-Mac activity relay: ticket stages, job events, skill activity, plus local → peer distribution.
// Generalized version of merge_stage_relay.js for activity events.
//
// createActivityRelay(): dispatch by kind, dedupe by (machine, seq) per kind, local only (never relayed onward).
// cleanActivityMessage(): make a /activity-event body safe (timestamp, machine, seq, payload).
// receive(): handle incoming activity from peers or local, dispatch by kind via handlers.

export const RELAY_TIMEOUT_MS = 2000
export const PEER_QUIET_MS = 60_000

function isValidSeq(val) {
  return typeof val === 'number' && val > 0
}

export function createActivityRelay({ peers = () => [], post, port = 7878, timeoutMs = RELAY_TIMEOUT_MS, quietMs = PEER_QUIET_MS, now = Date.now, log = () => {} }) {
  const lines = new Map() // host -> { tail: Promise, quietUntil: ms }
  function send(host, body) {
    const line = lines.get(host) || { tail: Promise.resolve(), quietUntil: 0 }
    lines.set(host, line)
    if (line.quietUntil > now()) return line.tail
    line.tail = line.tail.then(async () => {
      if (line.quietUntil > now()) return
      try {
        const res = await post(`http://${host}:${port}/activity-event`, body, { timeoutMs })
        if (res && res.ok === false) throw new Error(`answered ${res.status}`)
      } catch (e) {
        line.quietUntil = now() + quietMs
        log(`[activity-relay] ${host} did not take an event (${String(e?.message || e).slice(0, 80)}); skipped for ${Math.round(quietMs / 1000)} s`)
      }
    })
    return line.tail
  }
  return function relay(message) {
    if (!message || !message.kind || !message.payload) return Promise.resolve()
    let list = []
    try { list = peers() || [] } catch { list = [] }
    const body = { kind: message.kind, payload: message.payload, timestamp: message.timestamp || new Date().toISOString() }
    return Promise.allSettled(list.filter((p) => p && p.host).map((p) => send(p.host, body)))
  }
}

// A /activity-event body made safe: kind, payload, machine, seq, timestamp.
export function cleanActivityMessage(body) {
  if (!body || !body.kind || typeof body.kind !== 'string' || !body.payload || typeof body.payload !== 'object') return null
  const machine = body.payload?.machine
  const seq = body.payload?.seq
  if (!machine || typeof machine !== 'string' || !isValidSeq(seq)) return null
  const timestamp = body.payload?.timestamp || body.timestamp || new Date().toISOString()
  return { kind: body.kind, machine, seq, timestamp, payload: body.payload }
}

// Dispatch activity events by kind, deduplicating by (machine, seq) per kind. Local only.
export function createActivityReceiver() {
  const seen = new Map() // "kind:machine" -> Set of seq numbers
  return {
    receive(event, handlers = {}) {
      if (!event || !event.kind || !isValidSeq(event.seq) || !event.machine) return false
      const key = `${event.kind}:${event.machine}`
      const seqs = seen.get(key) || new Set()
      if (seqs.has(event.seq)) return false // duplicate
      seqs.add(event.seq)
      seen.set(key, seqs)

      // Keep the last 500 seqs per kind:machine to handle out-of-order arrivals
      if (seqs.size > 500) {
        const arr = [...seqs].sort((a, b) => a - b)
        seqs.clear()
        arr.slice(-500).forEach((s) => seqs.add(s))
      }

      const handler = handlers[event.kind]
      if (handler) {
        try {
          handler(event)
        } catch (e) {
          console.error(`[activity] handler for ${event.kind} failed:`, e)
        }
      }
      return true
    }
  }
}
