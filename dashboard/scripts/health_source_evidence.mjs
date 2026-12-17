// Evidence capture for #1260 (health status source lines and verdicts): drives the built app against synthetic
// health-status.json and registry fixtures for the four mock states (fresh, stale-but-green, grey/missing, legacy),
// capturing 900px and 1440px screenshots of each. Usage: HOME=<sandbox> node health_source_evidence.mjs <out-dir>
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

const NOW = new Date('2026-11-10T12:00:00Z').getTime()
const makeFixture = (name, overrides = {}) => {
  const defaults = {
    overall: 'green',
    generated_at: new Date(NOW - 5 * 60_000).toISOString(),
    checks: [
      { id: 'main:green', label: 'Main is green', severity: 'green', detail: 'main @ abc1234: 2143 passed, 9 skipped' }
    ],
    coverage: { covered: 1, total: 1, unmonitored_jobs: [] }
  }
  return { ...defaults, ...overrides }
}

const fixtures = {
  fresh: {
    file: 'fresh-health.json',
    data: makeFixture('fresh', {
      host: 'mac-mini-1',
      hardware_uuid: 'ABC-123',
      tolerance_s: 1200,
      generated_at: new Date(NOW - 5 * 60_000).toISOString()
    })
  },
  stale: {
    file: 'stale-health.json',
    data: makeFixture('stale', {
      host: 'mac-mini-1',
      hardware_uuid: 'ABC-123',
      tolerance_s: 1200,
      generated_at: new Date(NOW - 25 * 60_000).toISOString()
    })
  },
  missing: {
    file: 'missing-health.json',
    data: null // will not write the file
  },
  legacy: {
    file: 'legacy-health.json',
    data: makeFixture('legacy', {
      generated_at: new Date(NOW - 36 * 3600 * 1000).toISOString()
      // no host = legacy
    })
  }
}

// Set up registry
const registry = {
  devices: {
    'mac-mini-1': {
      kind: 'desktop',
      label: 'Desktop Mac',
      hardware_uuid: 'ABC-123',
      tailscale_hostname: 'mini'
    }
  }
}

// Write fixtures to temp dir
const logsDir = path.join(HOME, '.claude', 'logs')
fs.mkdirSync(logsDir, { recursive: true })
fs.writeFileSync(path.join(HOME, '.claude', 'marvin-network.json'), JSON.stringify(registry))

for (const [state, fixture] of Object.entries(fixtures)) {
  if (fixture.data) {
    fs.writeFileSync(path.join(logsDir, fixture.file), JSON.stringify(fixture.data))
  }
}

const bin = path.join(APP, 'node_modules/electron/dist/Electron.app/Contents/MacOS/Electron')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const port = await freePort()
const proc = spawn(bin, [APP, '--no-sandbox', `--remote-debugging-port=${port}`], { env: captureLaunchEnv(process.env), stdio: 'ignore' })

let b
try {
  for (let i = 0; i < 120 && !b; i++) { try { b = await chromium.connectOverCDP(`http://127.0.0.1:${port}`) } catch { await sleep(250) } }
  let page
  for (let i = 0; i < 40 && !page; i++) { page = b.contexts()[0]?.pages().find((p) => p.url() && !p.url().startsWith('devtools')); if (!page) await sleep(250) }

  const states = [
    { name: 'fresh', healthFile: fixtures.fresh.file, label: 'Fresh (5 min old)' },
    { name: 'stale', healthFile: fixtures.stale.file, label: 'Stale but green (25 min old)' },
    { name: 'missing', healthFile: null, label: 'Missing (no data yet)' },
    { name: 'legacy', healthFile: fixtures.legacy.file, label: 'Legacy (no host)' }
  ]

  for (const state of states) {
    // Update the health file for this state
    if (state.healthFile) {
      const src = path.join(logsDir, state.healthFile)
      const dst = path.join(logsDir, 'health-status.json')
      fs.copyFileSync(src, dst)
    } else {
      // Remove the file for missing state
      const dst = path.join(logsDir, 'health-status.json')
      if (fs.existsSync(dst)) fs.unlinkSync(dst)
    }

    await sleep(1000) // wait for trigger to reload

    for (const [w, name] of [[900, 'narrow'], [1440, 'wide']]) {
      await page.setViewportSize({ width: w, height: 800 })
      await sleep(500)

      // Navigate to health tab
      await page.evaluate(() => {
        const btn = [...document.querySelectorAll('button')].find((e) => e.textContent.includes('Health'))
        if (btn) btn.click()
      })
      await sleep(600)

      // Capture the overall badge + source line area
      await page.screenshot({ path: `${OUT}/1260-${state.name}-${name}.png`, clip: { x: 0, y: 100, width: w, height: 200 } })
      console.log(`shot: 1260-${state.name}-${name}.png`)
    }
  }

  console.log('all shots in', OUT)
} finally {
  await b?.close().catch(() => {})
  proc.kill('SIGTERM')
}
