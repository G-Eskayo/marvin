// Timers asked for by voice (marvin#1816). This file only remembers them; the device that was asked counts down and
// rings (lib/marvin_satellite.py for the Dots). They are on disk so a restart in the middle doesn't lose one.
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'fs'
import { homedir } from 'os'
import path from 'path'
import { randomUUID } from 'crypto'

export const DEFAULT_TIMERS_PATH = path.join(homedir(), '.claude', 'voice-timers.json')
export const MAX_SECONDS = 24 * 3600
const LATE_MS = 10 * 60 * 1000 // one that ended while everything was down still rings this late, never later

const valid = (t) => t && typeof t.id === 'string' && typeof t.device === 'string' && Number.isFinite(t.endsAt) && Number.isFinite(t.seconds)

export function createTimerStore({ path: file = DEFAULT_TIMERS_PATH, now = Date.now } = {}) {
  let timers = []
  if (existsSync(file)) {
    try {
      const saved = JSON.parse(readFileSync(file, 'utf-8'))
      timers = Array.isArray(saved) ? saved.filter(valid) : []
    } catch (err) {
      console.error(`voice-timers: ignoring malformed ${file}: ${err.message}`)
    }
  }
  const save = () => {
    mkdirSync(path.dirname(file), { recursive: true })
    writeFileSync(`${file}.tmp`, JSON.stringify(timers))
    renameSync(`${file}.tmp`, file)
  }
  const drop = (gone) => {
    const kept = timers.filter((t) => !gone(t))
    const n = timers.length - kept.length
    if (n) { timers = kept; save() }
    return n
  }

  return {
    // What the device should be counting, soonest first; includes one that just ended and hasn't rung yet.
    pending(device) {
      drop((t) => t.endsAt < now() - LATE_MS)
      return timers.filter((t) => t.device === device).sort((a, b) => a.endsAt - b.endsAt)
    },
    running(device) { return this.pending(device).filter((t) => t.endsAt > now()) },
    create({ device, seconds, name = null }) {
      const timer = { id: randomUUID(), device, seconds, name, endsAt: now() + seconds * 1000 }
      timers.push(timer)
      save()
      return timer
    },
    cancel(device, ids) { return drop((t) => t.device === device && ids.includes(t.id)) },
    rang(device, id) { return drop((t) => t.device === device && t.id === id) > 0 }
  }
}
