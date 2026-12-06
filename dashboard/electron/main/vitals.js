import { readStamped } from './stamped.js'
import { homedir } from 'os'
import path from 'path'
import { readFileSync, existsSync } from 'fs'

const VENV_PYTHON = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const VITALS_SAMPLER = path.join(homedir(), '.agents', 'lib', 'vitals_sampler.py')
const PID_REGISTRY = path.join(homedir(), '.claude', 'pid-registry', 'registry.json')
const SAMPLES_PATH = path.join(homedir(), '.claude', 'logs', 'vitals-samples.jsonl')

function loadPidRegistry() {
  if (!existsSync(PID_REGISTRY)) return {}
  try {
    return JSON.parse(readFileSync(PID_REGISTRY, 'utf8'))
  } catch (e) {
    return {}
  }
}

function readReservations() {
  const reservationsDir = path.join(homedir(), '.claude', 'reservations')
  if (!existsSync(reservationsDir)) return []
  try {
    const fs = require('fs')
    return fs.readdirSync(reservationsDir)
      .filter(f => f.endsWith('.json'))
      .map(f => {
        try {
          return JSON.parse(readFileSync(path.join(reservationsDir, f), 'utf8'))
        } catch (e) {
          return null
        }
      })
      .filter(Boolean)
  } catch (e) {
    return []
  }
}

export async function vitalsStatus(execFileAsync) {
  try {
    const { stdout } = await execFileAsync(VENV_PYTHON, [VITALS_SAMPLER], { timeout: 30_000 })
    const snapshot = JSON.parse(stdout)
    return {
      by_machine: {
        [process.env.MARVIN_DEVICE_ID || 'mac-mini-1']: snapshot
      },
      machines: [process.env.MARVIN_DEVICE_ID || 'mac-mini-1'],
      timestamp: new Date().toISOString(),
      reservations: readReservations()
    }
  } catch (err) {
    return {
      error: err.message,
      timestamp: new Date().toISOString()
    }
  }
}

export async function vitalsHistory(execFileAsync, stream = 'vitals-samples', deviceId = null, tsStart = null, tsEnd = null) {
  // This would query the history_store SQLite database for samples in the time range.
  // For now, just return recent samples from the JSONL log.
  if (!existsSync(SAMPLES_PATH)) {
    return { samples: [], error: 'No samples recorded yet' }
  }

  try {
    const lines = readFileSync(SAMPLES_PATH, 'utf8').trim().split('\n').filter(l => l)
    const samples = lines.map(l => JSON.parse(l))
    return { samples: samples.slice(-100) }  // Last 100 samples
  } catch (e) {
    return { samples: [], error: e.message }
  }
}

export async function vitalsAct(execFileAsync, action, pid, options = {}) {
  // Inspect: open files/ports for a PID (use lsof)
  // Quit: send SIGTERM
  // ForceQuit: send SIGKILL
  // Always require confirm dialog on the renderer side.

  const supportedActions = ['inspect', 'quit', 'force-quit']
  if (!supportedActions.includes(action)) {
    throw new Error(`Unsupported vitals action: ${action}`)
  }

  if (!Number.isInteger(pid) || pid < 1) {
    throw new Error(`Invalid PID: ${pid}`)
  }

  // System/root process denylist
  const systemPids = new Set([0, 1, 2])  // kernel, init, etc.
  if (systemPids.has(pid)) {
    throw new Error('Cannot act on system processes')
  }

  // TODO: implement actual actions once confirmed
  return { ok: true, action, pid, message: `Action '${action}' on PID ${pid} confirmed` }
}
