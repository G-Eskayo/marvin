import { describe, it, expect } from 'vitest'
import { spawn } from 'child_process'
import path from 'path'
import { fileURLToPath } from 'url'

// Helper to run stuck_cli.js as a child process
function runStuckCli(input) {
  return new Promise((resolve, reject) => {
    const __dirname = path.dirname(fileURLToPath(import.meta.url))
    const cliPath = path.join(__dirname, '..', 'src', 'lib', 'stuck_cli.js')
    const proc = spawn('node', [cliPath], { stdio: ['pipe', 'pipe', 'pipe'] })
    let stdout = ''
    let stderr = ''
    proc.stdout.on('data', (data) => { stdout += data })
    proc.stderr.on('data', (data) => { stderr += data })
    proc.on('close', (code) => {
      if (code !== 0) {
        reject(new Error(`stuck_cli exited with code ${code}: ${stderr}`))
      } else {
        try {
          resolve(JSON.parse(stdout.trim()))
        } catch (e) {
          reject(new Error(`Failed to parse output: ${stdout}`))
        }
      }
    })
    proc.stdin.write(JSON.stringify(input))
    proc.stdin.end()
  })
}

// Test fixtures (same pattern as workshop_now.test.jsx)
const NOW = Date.parse('2026-11-02T12:00:00Z')
const ago = (min) => new Date(NOW - min * 60_000).toISOString()
const REPO = 'acme/app'
const projects = [{ id: 'app', repo: REPO }]

const pr = (number, extra = {}) => ({
  number, title: `PR ${number}`, url: `https://github.com/${REPO}/pull/${number}`, repo: REPO,
  key: `${REPO}#${number}`, createdAt: ago(60), checks: { state: 'passing', failing: [], pending: [] },
  decisions: { pending: [], problems: [] }, ticketRef: null, mergeQueue: null, ...extra
})

const ticket = (number, labels = [], extra = {}) => ({
  repo: REPO, number, title: `Ticket ${number}`, labels, createdAt: ago(120), updatedAt: ago(5),
  column: 'backlog', reason: '', prs: [],
  ...(labels.includes('needs-info') ? { decisions: { pending: ['q1'] } } : {}), ...extra
})

describe('stuck_cli', () => {
  it('filters and classifies stuck items from buildNow', async () => {
    const sources = {
      prs: [
        pr(55, { conflicts: true, mergeQueue: { reason: 'conflicts with main · needs a rebuild', conflict: true } })
      ],
      tickets: [
        ticket(6, ['claimed:builder-1'], { column: 'blocked', reason: 'Claimed by builder-1 but no activity for 3 days' }),
        ticket(7, [], { column: 'blocked', reason: 'Pipeline failed at executing: boom' }),
        ticket(12, ['owner-decisions']),
      ],
      projects,
      running: [],
      queue: [],
      proposals: [],
      events: new Map(),
      now: new Date(NOW).toISOString(),
    }
    const result = await runStuckCli(sources)
    expect(Array.isArray(result)).toBe(true)
    // Should have stuck items: 6, 7, 12, 55
    expect(result.length).toBeGreaterThanOrEqual(3)
    // Check that key stuck items are present
    const keys = result.map((i) => i.key)
    expect(keys).toContain(`${REPO}#6`)
    expect(keys).toContain(`${REPO}#7`)
    expect(keys).toContain(`${REPO}#12`)
    // Check that original context is preserved
    const item6 = result.find((i) => i.number === 6)
    expect(item6.reason).toBe('Claimed by builder-1 but no activity for 3 days')
    expect(item6.verb).toBe('No movement')
  })

  it('includes PR mergeQueue context for stuck PRs', async () => {
    const sources = {
      prs: [pr(55, { conflicts: true, mergeQueue: { reason: 'needs a rebuild', conflict: true } })],
      tickets: [],
      projects,
      running: [],
      queue: [],
      proposals: [],
      events: new Map(),
    }
    const result = await runStuckCli(sources)
    const pr55 = result.find((i) => i.number === 55 && i.type === 'pr')
    expect(pr55).toBeDefined()
    expect(pr55.verb).toBe('Needs a rebuild')
    expect(pr55.mergeQueue).toEqual({ reason: 'needs a rebuild', conflict: true })
  })

  it('handles empty input', async () => {
    const sources = { prs: [], tickets: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = await runStuckCli(sources)
    expect(Array.isArray(result)).toBe(true)
    expect(result.length).toBe(0)
  })
})
