// Evidence capture for box-busy override (ADR 0074 amendment): when an idle box has a VM build in progress,
// mark it busy in the Activity tab. The fixture uses the 2026-12-02 incident values: a box 48 min into a build.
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

// Fixture: box 48 min into a VM build (2026-12-02 incident time 05:00 UTC, now 05:48 UTC)
const now = new Date('2026-12-02T05:48:00Z')
const buildStart = new Date('2026-12-02T05:00:00Z')
const devices = [
  { id: 'mac-mini-1', kind: 'desktop', self: true, state: 'idle' },
  {
    id: 'mac-mini-2012',
    kind: 'desktop',
    self: false,
    state: 'busy',
    task: 'marvin#677 (VM build)',
    startedAt: buildStart.toISOString(),
    tickets: [
      { id: 'box:G-Eskayo/marvin#677', label: 'marvin#677 (VM build)', started_at: buildStart.toISOString(), pending_settle: false }
    ]
  }
]

fs.mkdirSync(path.join(HOME, 'fixture'), { recursive: true })
const FIXTURE = path.join(HOME, 'fixture', 'device-fixture.json')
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
try {
  for (const width of [1280, 860]) {
    await page.setViewportSize({ width, height: 900 })
    if (width === 1280) {
      await sleep(2000)
      // Click Activity tab button first (not the default)
      await page.locator('button', { hasText: 'Activity' }).first().click()
      await sleep(2000)
    }
    // Wait for and screenshot the mac-mini-2012 card
    const card = page.locator('[data-testid=device-columns]').locator('div').filter({ hasText: 'mac-mini-2012' }).first()
    await card.scrollIntoViewIfNeeded()
    await sleep(500)
    await card.screenshot({ path: path.join(OUT, `device-box-busy-${width}.png`) })
    console.log('shot', width)
  }
} catch (e) {
  await page.screenshot({ path: path.join(OUT, 'debug-window.png') })
  throw e
} finally {
  await b.close()
  proc.kill('SIGTERM')
}
