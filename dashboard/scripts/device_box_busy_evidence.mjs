// Evidence capture for box-ticket busy override (ADR 0074): idle Mac Mini becomes busy when
// a non-settle-pending (VM build) box ticket is active. Replicates the 2026-12-02 incident where
// the box had a building ticket but showed idle.
// Usage: HOME=<sandbox> node device_box_busy_evidence.mjs <out-dir>
import { chromium } from 'playwright-core'
import { spawn } from 'node:child_process'
import path from 'node:path'
import fs from 'node:fs'
import { captureLaunchEnv } from '../src/lib/screenshot_capture.js'
import { freePort } from '../src/lib/cdp_capture.js'

const APP = path.resolve(import.meta.dirname, '..')
const [OUT] = process.argv.slice(2)
const HOME = process.env.HOME
if (!OUT || !HOME || !HOME.includes('sandbox')) {
  console.error('usage: HOME=<a sandbox dir, path containing "sandbox"> node device_box_busy_evidence.mjs <out-dir>')
  process.exit(1)
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// Fixture: a device list with mac-mini-2012 idle, then a box ticket makes it busy.
// started_at ~48 minutes ago to show elapsed time, mirroring the 2026-12-02 incident.
const NOW = new Date()
const STARTED = new Date(NOW.getTime() - 48 * 60 * 1000).toISOString()

const devices = [
  {
    id: 'mac-mini-1',
    kind: 'desktop',
    self: true,
    state: 'idle'
  },
  {
    id: 'mac-mini-2012',
    kind: 'desktop',
    self: false,
    state: 'busy',
    task: 'marvin#1234 (VM build)',
    startedAt: STARTED,
    tickets: [
      {
        id: 'box:G-Eskayo/marvin#1234',
        label: 'marvin#1234 (VM build)',
        started_at: STARTED,
        pending_settle: false
      }
    ]
  },
  {
    id: 'macbook-pro-1',
    kind: 'laptop',
    self: false,
    state: 'idle'
  }
]

fs.mkdirSync(path.join(HOME, 'fixture'), { recursive: true })
const FIXTURE = path.join(HOME, 'fixture', 'device-box-busy.json')
fs.writeFileSync(FIXTURE, JSON.stringify(devices))
fs.mkdirSync(OUT, { recursive: true })

const bin = path.join(APP, 'node_modules/electron/dist/Electron.app/Contents/MacOS/Electron')
const port = await freePort()
const env = { ...captureLaunchEnv(process.env), MARVIN_DEVICE_FIXTURE: FIXTURE }
const proc = spawn(bin, [APP, '--no-sandbox', `--remote-debugging-port=${port}`], { env, stdio: 'ignore' })
let b
for (let i = 0; i < 120 && !b; i++) { try { b = await chromium.connectOverCDP(`http://127.0.0.1:${port}`) } catch { await sleep(250) } }
let page
for (let i = 0; i < 40 && !page; i++) { page = b.contexts()[0]?.pages().find((p) => p.url() && !p.url().startsWith('devtools')); if (!page) await sleep(250) }
if (!page) {
  console.error('app did not start')
  process.kill(proc.pid, 'SIGKILL')
  process.exit(1)
}

// Wait for the Activity tab to render and show device columns
await page.waitForSelector('[data-testid=device-columns]', { timeout: 20_000 })
await sleep(1000)

// Screenshot the device columns with the mac-mini-2012 card showing busy state from box ticket
const screenshot = await page.screenshot({ path: path.join(OUT, 'device-box-busy.png'), fullPage: false })
console.log(`Evidence: ${path.join(OUT, 'device-box-busy.png')} (${screenshot.length} bytes)`)

process.kill(proc.pid, 'SIGKILL')
