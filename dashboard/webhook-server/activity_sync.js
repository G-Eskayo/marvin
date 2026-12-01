import { readFileSync, writeFileSync, readdirSync, existsSync, mkdirSync } from 'fs'
import { homedir } from 'os'
import path from 'path'
import { STAGES_DIR, readStages, stageKey } from './ticket_stages.js'
import { loadWatermarks, updateWatermark } from './activity_watermarks.js'
import { allowedPeerAddress } from './merge_stage_relay.js'
import { NETWORK_PATH } from '../electron/main/device_identity.js'

const JOBS_DIR = path.join(homedir(), '.claude', 'logs', 'jobs')
const ACTIVITY_DIR = path.join(homedir(), '.agents', 'brain-map')
const ACTIVITY_PATH = path.join(ACTIVITY_DIR, 'activity.jsonl')

function loadRegistry() {
  try {
    return JSON.parse(readFileSync(NETWORK_PATH, 'utf-8')).devices || {}
  } catch {
    return {}
  }
}

function isValidMachine(machine) {
  const registry = loadRegistry()
  return machine in registry
}

// Apply a single event to the appropriate local store
export function applyActivityEvent(event) {
  if (!event || typeof event !== 'object') return false
  if (typeof event.machine !== 'string' || !isValidMachine(event.machine)) return false

  const kind = event.kind || ''

  if (kind === 'ticket-stage') {
    if (!event.ticket_number || !event.repo) return false
    // Append to the ticket's stage file (which already has locking in ticket_stages.js)
    try {
      const file = path.join(STAGES_DIR, `${stageKey(event.repo, event.ticket_number)}.json`)
      let events = []
      if (existsSync(file)) {
        events = JSON.parse(readFileSync(file, 'utf-8'))
      }
      events.push({ ...event.data, machine: event.machine, seq: event.seq })
      writeFileSync(file, JSON.stringify(events, null, 2))
      return true
    } catch {
      return false
    }
  } else if (kind === 'job-event') {
    if (!event.job) return false
    try {
      const file = path.join(JOBS_DIR, `${event.job}.${event.machine}.json`)
      let doc = { job: event.job, label: event.label || event.job, runs: [] }
      if (existsSync(file)) {
        doc = JSON.parse(readFileSync(file, 'utf-8'))
      }
      doc.runs = (doc.runs || []).concat([event.data]).slice(-20) // keep last 20
      mkdirSync(JOBS_DIR, { recursive: true })
      writeFileSync(file, JSON.stringify(doc))
      return true
    } catch {
      return false
    }
  } else if (kind === 'map-line') {
    // Append to activity.jsonl with machine field
    try {
      mkdirSync(ACTIVITY_DIR, { recursive: true })
      let lines = []
      if (existsSync(ACTIVITY_PATH)) {
        lines = readFileSync(ACTIVITY_PATH, 'utf-8').split('\n').filter(l => l)
      }
      const withMachine = { ...event.data, machine: event.machine, seq: event.seq }
      lines.push(JSON.stringify(withMachine))
      lines = lines.slice(-500) // MAX_LINES
      writeFileSync(ACTIVITY_PATH, lines.join('\n') + '\n')
      return true
    } catch {
      return false
    }
  }
  return false
}

// Handle POST /activity-push: apply one event if seq > watermark
export async function handleActivityPush(req, res, readBody) {
  if (!allowedPeerAddress(req.socket?.remoteAddress)) {
    res.writeHead(403, { 'Content-Type': 'application/json' }).end('{"ok":false}')
    return
  }
  let body = null
  try {
    const text = await readBody(req, 64 * 1024)
    body = JSON.parse(text)
  } catch {
    res.writeHead(400, { 'Content-Type': 'application/json' }).end('{"ok":false}')
    return
  }

  if (!body || typeof body !== 'object') {
    res.writeHead(400, { 'Content-Type': 'application/json' }).end('{"ok":false}')
    return
  }

  const { event } = body
  if (!event) {
    res.writeHead(400, { 'Content-Type': 'application/json' }).end('{"ok":false}')
    return
  }

  // Check watermark
  const watermark = loadWatermarks()[event.machine] || 0
  if (event.seq <= watermark) {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end('{"ok":true,"dedup":true}')
    return
  }

  // Apply and update watermark
  if (applyActivityEvent(event)) {
    updateWatermark(event.machine, event.seq)
    res.writeHead(200, { 'Content-Type': 'application/json' }).end('{"ok":true}')
  } else {
    res.writeHead(400, { 'Content-Type': 'application/json' }).end('{"ok":false}')
  }
}

// Handle GET /activity-events?since=N: return this machine's events with seq > N
export function handleActivityEventsGet(req, res) {
  if (!allowedPeerAddress(req.socket?.remoteAddress)) {
    res.writeHead(403, { 'Content-Type': 'application/json' }).end('{"ok":false}')
    return
  }

  const url = new URL(req.url, 'http://localhost')
  const since = parseInt(url.searchParams.get('since') || '0', 10)

  const events = []

  // Scan ticket-stages
  if (existsSync(STAGES_DIR)) {
    for (const f of readdirSync(STAGES_DIR)) {
      if (!f.endsWith('.json')) continue
      try {
        const stages = JSON.parse(readFileSync(path.join(STAGES_DIR, f), 'utf-8'))
        if (Array.isArray(stages)) {
          for (const stage of stages) {
            if (stage.seq && stage.seq > since) {
              events.push({
                kind: 'ticket-stage',
                machine: stage.machine,
                seq: stage.seq,
                timestamp: stage.timestamp,
                data: stage
              })
            }
          }
        }
      } catch {}
    }
  }

  // Scan jobs
  if (existsSync(JOBS_DIR)) {
    for (const f of readdirSync(JOBS_DIR)) {
      if (!f.endsWith('.json')) continue
      try {
        const doc = JSON.parse(readFileSync(path.join(JOBS_DIR, f), 'utf-8'))
        if (doc.runs && Array.isArray(doc.runs)) {
          for (const run of doc.runs) {
            if (run.seq && run.seq > since) {
              events.push({
                kind: 'job-event',
                machine: run.machine,
                seq: run.seq,
                timestamp: run.started_at,
                job: doc.job,
                label: doc.label,
                data: run
              })
            }
          }
        }
      } catch {}
    }
  }

  // Scan activity.jsonl
  if (existsSync(ACTIVITY_PATH)) {
    try {
      const lines = readFileSync(ACTIVITY_PATH, 'utf-8').split('\n').filter(l => l)
      for (const line of lines) {
        const entry = JSON.parse(line)
        if (entry.seq && entry.seq > since) {
          events.push({
            kind: 'map-line',
            machine: entry.machine,
            seq: entry.seq,
            timestamp: entry.ts,
            data: entry
          })
        }
      }
    } catch {}
  }

  // Sort by seq and cap per response
  events.sort((a, b) => a.seq - b.seq)
  const capped = events.slice(0, 100)

  res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ events: capped }))
}
