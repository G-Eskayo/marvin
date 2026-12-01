import { homedir } from 'os'
import path from 'path'
import fs from 'fs'

const RESOURCES_LOG_DIR = path.join(homedir(), '.claude', 'logs')

export async function readResourcesSamples(device) {
  const logPath = path.join(RESOURCES_LOG_DIR, `machine-resources.${device}.jsonl`)
  const samples = []
  let isStale = true

  try {
    if (!fs.existsSync(logPath)) {
      return { samples: [], isStale: true }
    }

    const content = fs.readFileSync(logPath, 'utf-8')
    const lines = content.split('\n').filter(l => l.trim())

    for (const line of lines) {
      try {
        const sample = JSON.parse(line)
        samples.push(sample)
      } catch (e) {
        // Skip malformed lines
      }
    }

    // Check staleness: if latest sample is older than 60s (2 * 30s interval), mark stale
    if (samples.length > 0) {
      const latest = samples[samples.length - 1]
      if (latest.timestamp) {
        const ageS = Math.floor(Date.now() / 1000) - latest.timestamp
        isStale = ageS > 60
      }
    }
  } catch (err) {
    console.error(`Error reading resources for ${device}:`, err)
  }

  return { samples, isStale }
}
