// Node mirror of ~/.agents/lib/job_events.py's on-disk shape.
// Keeps the last 20 job runs per job, persisted to disk (~/.claude/logs/jobs/<job>.json).

import { readFileSync, writeFileSync, mkdirSync, existsSync, readdirSync, renameSync } from 'fs'
import { homedir } from 'os'
import path from 'path'

export const KEEP_RUNS = 20
export const JOBS_DIR = path.join(homedir(), '.claude', 'logs', 'jobs')

function getJobFile(jobId) {
  return path.join(JOBS_DIR, `${jobId}.json`)
}

export function recordJobRun(jobId, run) {
  if (!jobId || !run || typeof run !== 'object') return
  try {
    mkdirSync(JOBS_DIR, { recursive: true })
    const jobFile = getJobFile(jobId)

    // Read current doc or create new
    let doc = { job: jobId, label: run.label || jobId, runs: [] }
    if (existsSync(jobFile)) {
      try {
        const existing = JSON.parse(readFileSync(jobFile, 'utf-8'))
        if (existing && typeof existing === 'object' && Array.isArray(existing.runs)) {
          doc = existing
        }
      } catch { /* use new doc */ }
    }

    // Replace existing run with same id or append
    const runs = doc.runs.filter((r) => r.id !== run.id)
    runs.push(run)
    doc.runs = runs.slice(-KEEP_RUNS)
    doc.label = run.label || doc.label || jobId

    // Write atomically
    const tmpFile = jobFile + '.tmp'
    writeFileSync(tmpFile, JSON.stringify(doc, null, 2))
    renameSync(tmpFile, jobFile)
  } catch { /* fail soft */ }
}

export function getJobRuns(jobId) {
  if (!jobId) return null
  try {
    const jobFile = getJobFile(jobId)
    if (existsSync(jobFile)) {
      return JSON.parse(readFileSync(jobFile, 'utf-8'))
    }
  } catch { /* return null */ }
  return null
}

export function listJobs() {
  try {
    mkdirSync(JOBS_DIR, { recursive: true })
    if (!existsSync(JOBS_DIR)) return []
    const files = []
    for (const file of readdirSync(JOBS_DIR)) {
      if (file.endsWith('.json') && !file.endsWith('.tmp')) {
        const jobFile = path.join(JOBS_DIR, file)
        try {
          const doc = JSON.parse(readFileSync(jobFile, 'utf-8'))
          if (doc && typeof doc === 'object') files.push(doc)
        } catch { /* skip */ }
      }
    }
    return files
  } catch { return [] }
}

export function getJob(jobId) {
  return getJobRuns(jobId)
}
