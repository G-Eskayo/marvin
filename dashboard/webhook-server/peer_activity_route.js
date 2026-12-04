// GET /peer-activity?since=&machine=&kind= (generalized copy_route)
// Read-only: returns filtered activity from the local store for gap-triggered backfill on other Macs.
// Only loopback and Tailscale addresses allowed (security: same rule as /merge-stage).
//
// Query params:
//   since: ISO timestamp, return events after this time
//   machine: filter by producing machine (optional)
//   kind: filter by event kind (optional)

import { readFileSync } from 'fs'
import os from 'os'
import path from 'path'
import { allowedPeerAddress } from './merge_stage_relay.js'

const send = (res, status, body) => res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }).end(body)

function readPersistedActivity() {
  try {
    const activityPath = path.join(os.homedir(), '.claude', 'logs', 'activity.jsonl')
    const lines = readFileSync(activityPath, 'utf-8').split('\n').filter((l) => l.trim())
    return lines.map((line) => {
      try { return JSON.parse(line) } catch { return null }
    }).filter(Boolean)
  } catch {
    return []
  }
}

export function peerActivityRoute(req, res, { events = null } = {}) {
  // Allow passing events directly for testing, otherwise read from disk
  if (events === null) events = readPersistedActivity()
  const url = String(req.url || '')
  const pathname = url.split('?')[0]
  if (pathname !== '/peer-activity') return false

  if (!allowedPeerAddress(req.socket?.remoteAddress)) {
    send(res, 403, JSON.stringify({ error: 'forbidden' }))
    return true
  }

  if (req.method !== 'GET') {
    send(res, 405, JSON.stringify({ error: 'GET only' }))
    return true
  }

  // Parse query params
  const query = new URLSearchParams(url.split('?')[1] || '')
  const since = query.get('since')
  const machine = query.get('machine')
  const kind = query.get('kind')

  // Filter events by query params
  let filtered = events
  if (since) {
    const sinceTime = new Date(since).getTime()
    if (!isNaN(sinceTime)) {
      filtered = filtered.filter((e) => new Date(e.at || '').getTime() > sinceTime)
    }
  }
  if (machine) {
    filtered = filtered.filter((e) => e.machine === machine)
  }
  if (kind) {
    filtered = filtered.filter((e) => e.kind === kind)
  }

  // Return the filtered list
  send(res, 200, JSON.stringify(filtered))
  return true
}
