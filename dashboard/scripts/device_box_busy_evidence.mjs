// Evidence capture for box showing pending VM build when idle (ADR 0074): the built app against a sandbox HOME
// and a fixed device list (MARVIN_DEVICE_FIXTURE). The screenshot shows the device card with the box in busy state.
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

// Create fixture with a box in busy state (showing a pending VM build)
// Use a realistic ~48 minute old timestamp to show elapsed time
const thirtyMinutesAgo = new Date(Date.now() - 48 * 60 * 1000).toISOString()
const devices = [
  {
    id: 'mac-mini-1',
    kind: 'desktop',
    self: true,
    state: 'idle',
    task: null,
    startedAt: null,
    why: null
  },
  {
    id: 'mac-mini-2012',
    kind: 'desktop',
    self: false,
    state: 'busy',
    task: 'marvin#7 (VM build)',
    startedAt: thirtyMinutesAgo,
    why: null,
    tickets: [
      {
        id: 'box:G-Eskayo/marvin#7',
        label: 'marvin#7 (VM build)',
        started_at: thirtyMinutesAgo,
        pending_settle: false
      }
    ]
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

let b, page
try {
  // Connect to Electron via CDP
  for (let i = 0; i < 120 && !b; i++) {
    try {
      b = await chromium.connectOverCDP(`http://127.0.0.1:${port}`)
    } catch {
      await sleep(250)
    }
  }
  if (!b) throw new Error('Could not connect to Electron on CDP')

  // Find the application page
  for (let i = 0; i < 40 && !page; i++) {
    page = b.contexts()[0]?.pages().find((p) => p.url() && !p.url().startsWith('devtools'))
    if (!page) await sleep(250)
  }
  if (!page) throw new Error('Could not find application page')

  for (const width of [1280, 860]) {
    await page.setViewportSize({ width, height: 900 })
    if (width === 1280) {
      await sleep(2000)
      await page.locator('button', { hasText: 'Activity' }).click()
      await sleep(1500)
    }
    await sleep(1000)
    // Find the device card for mac-mini-2012 showing busy state
    const c = page.locator('[data-testid="device-columns"]').first()
    await c.scrollIntoViewIfNeeded()
    await c.screenshot({ path: path.join(OUT, `device-box-busy-${width}.png`) })
    console.log('shot', width)
  }
} catch (e) {
  if (page) {
    try {
      await page.screenshot({ path: path.join(OUT, 'debug-window.png') })
    } catch {}
  }
  throw e
} finally {
  if (b) {
    try {
      await b.close()
    } catch {}
  }
  proc.kill('SIGTERM')
}
