// Evidence capture for #1260 (health verdict age, source lines, stale-banner builders): drives the built app against a
// sandboxed HOME with synthetic health-status.json and registry fixtures for all four mock states (fresh, stale-but-green,
// grey/missing, legacy). Two widths (900px and 1440px per AC5 requirement).
// Usage: HOME=<sandbox> node health_source_evidence.mjs <out-dir>
import { chromium } from 'playwright-core'
import { spawn } from 'node:child_process'
import path from 'node:path'
import fs from 'node:fs'
import os from 'node:os'
import { captureLaunchEnv } from '../src/lib/screenshot_capture.js'
import { freePort } from '../src/lib/cdp_capture.js'

const APP = path.resolve(import.meta.dirname, '..')
const [OUT] = process.argv.slice(2)
const HOME = process.env.HOME
if (!OUT || HOME === os.userInfo().homedir) {
  console.error('usage: HOME=<sandbox> node health_source_evidence.mjs <out-dir>')
  process.exit(1)
}
fs.mkdirSync(OUT, { recursive: true })

// Set up synthetic fixtures in the sandbox
const claudeDir = path.join(HOME, '.claude')
const logsDir = path.join(claudeDir, 'logs')
fs.mkdirSync(logsDir, { recursive: true })

const baseHealth = {
  overall: 'green',
  coverage: { covered: 7, total: 7, fraction: 1, unmonitored_jobs: [] },
  anomaly: null,
  checks: [
    { id: 'repo:sync:~/.claude@macbook-pro-1', label: '~/.claude sync -- macbook-pro-1', severity: 'green', checked_at: new Date().toISOString(), detail: 'synced' },
    { id: 'repo:sync:~/.claude@mac-mini-1', label: '~/.claude sync -- mac-mini-1', severity: 'green', checked_at: new Date().toISOString(), detail: 'synced' },
    { id: 'machine:mac-mini-1', label: 'Machine: mac-mini-1', severity: 'green', checked_at: new Date().toISOString(), detail: 'responsive' },
    { id: 'disk:space@mac-mini-1', label: 'Disk space -- mac-mini-1', severity: 'green', checked_at: new Date().toISOString(), detail: '120 GiB free' },
    { id: 'jobs:exit@mac-mini-1', label: 'Scheduled jobs -- mac-mini-1', severity: 'green', checked_at: new Date().toISOString(), detail: 'all clean' },
    { id: 'main:green', label: 'Main is green', severity: 'green', checked_at: new Date().toISOString(), detail: 'all pass' }
  ],
  recent_errors: []
}

const states = [
  {
    name: 'fresh',
    health: { ...baseHealth, generated_at: new Date().toISOString(), host: 'mac-mini-1', hardware_uuid: 'U-MINI', tolerance_s: 1200 }
  },
  {
    name: 'stale-but-green',
    health: { ...baseHealth, generated_at: new Date(Date.now() - 25 * 60 * 1000).toISOString(), host: 'mac-mini-1', hardware_uuid: 'U-MINI', tolerance_s: 1200 }
  },
  {
    name: 'grey-missing',
    health: null
  },
  {
    name: 'legacy',
    health: { ...baseHealth, generated_at: new Date(Date.now() - 86400000).toISOString(), overall: 'green', checks: [] }
  }
]

const registry = {
  'mac-mini-1': { hardware_uuid: 'U-MINI', display_name: 'Mac mini', kind: 'desktop', tailscale_hostname: 'mac-mini-1.tailscale' },
  'macbook-pro-1': { hardware_uuid: 'U-MBP', display_name: 'MacBook Pro', kind: 'laptop', tailscale_hostname: 'macbook-pro-1.tailscale' }
}

// Set up network registry
const networkFile = path.join(claudeDir, 'marvin-network.json')
fs.writeFileSync(networkFile, JSON.stringify({ devices: registry }))

const bin = path.join(APP, 'node_modules/electron/dist/Electron.app/Contents/MacOS/Electron')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const port = await freePort()
const proc = spawn(bin, [APP, '--no-sandbox', `--remote-debugging-port=${port}`], { env: captureLaunchEnv(process.env), stdio: 'ignore' })
let b
try {
  for (let i = 0; i < 120 && !b; i++) { try { b = await chromium.connectOverCDP(`http://127.0.0.1:${port}`) } catch { await sleep(250) } }
  let page
  for (let i = 0; i < 40 && !page; i++) { page = b.contexts()[0]?.pages().find((p) => p.url() && !p.url().startsWith('devtools')); if (!page) await sleep(250) }
  // Any key skips the boot sequence (BootSequence.jsx), once it is playing: keep pressing until it has gone. Without
  // this every shot was the boot screen, not the Health tab.
  await page.locator('main').waitFor({ timeout: 30000 })
  for (let i = 0; i < 80; i++) {
    if (!(await page.locator('.boot-root').count())) { if (i > 4) break } else await page.keyboard.press('Escape')
    await sleep(300)
  }

  for (const state of states) {
    if (state.health) {
      fs.writeFileSync(path.join(logsDir, 'health-status.json'), JSON.stringify(state.health))
    } else {
      try { fs.unlinkSync(path.join(logsDir, 'health-status.json')) } catch {}
    }
    await sleep(1200) // let the app reload the health file
    for (const [w, name] of [[900, '900px'], [1440, '1440px']]) {
      await page.setViewportSize({ width: w, height: 800 })
      await sleep(600)
      // Leave the tab and come back: Health reads health-status.json when it mounts, so staying on it would show the
      // first state in every shot.
      for (const tab of ['Metrics', 'Health']) {
        await page.evaluate((t) => {
          const btn = [...document.querySelectorAll('nav button')].find((e) => e.textContent.trim().startsWith(t))
          if (btn) btn.click()
        }, tab)
        await sleep(500)
      }
      await sleep(1000)
      await page.screenshot({ path: `${OUT}/1260-health-${state.name}-${name}.png` })
      console.log('shot', `1260-health-${state.name}-${name}`)
    }
  }
  console.log('shots in', OUT)
} finally {
  await b?.close().catch(() => {})
  proc.kill('SIGTERM')
}
