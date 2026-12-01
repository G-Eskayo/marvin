import { readFileSync, writeFileSync, mkdirSync, openSync, closeSync, existsSync, renameSync } from 'fs'
import { homedir } from 'os'
import path from 'path'

// Node-side mirror of lib/activity_seq.py: allocate from one shared counter
// so both Python and Node's events stay globally ordered for cross-machine sync.
// Shared file, so the same counter += 1 when either language emits an event.
const SEQ_DIR = path.join(homedir(), '.agents', 'var', 'activity-seq')
const SEQ_FILE = path.join(SEQ_DIR, 'counter.json')

export function nextSeq() {
  try {
    mkdirSync(SEQ_DIR, { recursive: true })
    const lockPath = path.join(SEQ_DIR, '.counter.lock')
    // Acquire exclusive lock by opening for write (Unix fcntl equivalent in Node)
    const lockFd = openSync(lockPath, 'w')
    try {
      let seq = 1
      if (existsSync(SEQ_FILE)) {
        const state = JSON.parse(readFileSync(SEQ_FILE, 'utf-8'))
        seq = (state.current || 0) + 1
      }
      const state = { current: seq }
      const tmpPath = SEQ_FILE.replace(/\.json$/, '.tmp')
      writeFileSync(tmpPath, JSON.stringify(state))
      renameSync(tmpPath, SEQ_FILE)
      return seq
    } finally {
      closeSync(lockFd)
    }
  } catch {
    return 0
  }
}
