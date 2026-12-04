// Cross-machine activity relay for ticket stages, job steps, and skill activity.
// Generalizes merge_stage_relay.js for activity events (kind, payload) instead of merge progress.
//
//   createActivityRelay(peers, post): relay activity to other Macs, best-effort.
//   createLiveActivity(cap): track the latest activity per (machine, kind).
//   cleanActivityMessage(body): validate and sanitize an activity message.

export const RELAY_TIMEOUT_MS = 2000
export const PEER_QUIET_MS = 60_000

const VALID_KINDS = new Set(['ticket_stage', 'job_step', 'job_finish', 'skill_activity'])

export function createActivityRelay({ peers = () => [], post, port = 7878, timeoutMs = RELAY_TIMEOUT_MS, quietMs = PEER_QUIET_MS, now = Date.now, log = () => {} }) {
  const lines = new Map() // host -> { tail: Promise, quietUntil: ms }
  function send(host, body) {
    const line = lines.get(host) || { tail: Promise.resolve(), quietUntil: 0 }
    lines.set(host, line)
    if (line.quietUntil > now()) return line.tail
    line.tail = line.tail.then(async () => {
      if (line.quietUntil > now()) return // went quiet while this one waited: drop it
      try {
        const res = await post(`http://${host}:${port}/peer-activity`, body, { timeoutMs })
        if (res && res.ok === false) throw new Error(`answered ${res.status}`)
      } catch (e) {
        line.quietUntil = now() + quietMs
        log(`[activity-relay] ${host} did not take an event (${String(e?.message || e).slice(0, 80)}); skipped for ${Math.round(quietMs / 1000)} s`)
      }
    })
    return line.tail
  }
  return function relay(message) {
    if (!message || !message.kind || !message.machine) return Promise.resolve()
    let list = []
    try { list = peers() || [] } catch { list = [] }
    // Add seq for ordering
    const seq = (relay.seq = (relay.seq || 0) + 1)
    const body = { ...message, seq }
    return Promise.allSettled(list.filter((p) => p && p.host).map((p) => send(p.host, body)))
  }
}

export function createLiveActivity({ cap = 50, now = Date.now } = {}) {
  const live = new Map() // "machine:kind" -> { kind, machine, payload, at }
  return {
    update(machine, kind, event) {
      if (!machine || !kind || !event) return
      const key = `${machine}:${kind}`
      live.delete(key)
      live.set(key, event)
      while (live.size > cap) live.delete(live.keys().next().value)
    },
    get: (key) => live.get(key) || null,
    all: () => [...live.values()],
  }
}

// A /peer-activity body made safe to hand on: a valid kind, machine, payload, and timestamp.
export function cleanActivityMessage(body) {
  if (!body || typeof body !== 'object') return null
  if (!VALID_KINDS.has(body.kind) || !body.machine || !body.payload || !body.at) return null
  return body
}

// What an activity event goes three ways, the same message each time: the live record,
// the dashboard on this Mac, and the other Macs. Never throws and never waits.
export function activityFanOut({ machine = null, live, local, relay }) {
  return (event) => {
    try { live?.update(event.machine || machine, event.kind, event) } catch { }
    try { local?.(event) } catch { }
    try { Promise.resolve(relay?.(event)).catch(() => {}) } catch { }
  }
}
