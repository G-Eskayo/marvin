import { readFileSync, writeFileSync, mkdirSync, existsSync, openSync, closeSync, renameSync } from 'fs'
import { homedir } from 'os'
import path from 'path'

// Node-side mirror of lib/activity_watermarks.py: track the highest seq
// applied for each remote machine, to deduplicate and detect gaps.
const WATERMARKS_PATH = path.join(homedir(), '.claude', 'logs', 'activity-watermarks.json')

export function loadWatermarks() {
  if (!existsSync(WATERMARKS_PATH)) return {}
  try {
    return JSON.parse(readFileSync(WATERMARKS_PATH, 'utf-8'))
  } catch {
    return {}
  }
}

export function saveWatermarks(watermarks) {
  const dir = path.dirname(WATERMARKS_PATH)
  mkdirSync(dir, { recursive: true })
  const lockPath = path.join(dir, '.watermarks.lock')
  const lockFd = openSync(lockPath, 'w')
  try {
    const tmpPath = WATERMARKS_PATH.replace(/\.json$/, '.tmp')
    writeFileSync(tmpPath, JSON.stringify(watermarks))
    renameSync(tmpPath, WATERMARKS_PATH)
  } finally {
    closeSync(lockFd)
  }
}

export function updateWatermark(machine, seq) {
  const watermarks = loadWatermarks()
  const current = watermarks[machine] || 0
  if (seq > current) {
    watermarks[machine] = seq
    saveWatermarks(watermarks)
  }
}

export function getWatermark(machine) {
  return loadWatermarks()[machine] || 0
}
