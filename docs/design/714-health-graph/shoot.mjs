// Screenshots of the #714 Health graph mock-up: 2 fixtures × 2 drill-down levels × 2 widths = 8 shots.
// Reuses 847's playwright-core/Chrome-env pattern.
//
//   node docs/design/714-health-graph/shoot.mjs <outDir>
//
// Needs Google Chrome; playwright-core comes from ~/.agents/dashboard/node_modules (no install in a worktree).
import { createRequire } from 'module'
import { mkdirSync } from 'fs'
import { homedir } from 'os'
import path from 'path'
import { fileURLToPath, pathToFileURL } from 'url'

const here = path.dirname(fileURLToPath(import.meta.url))
const require = createRequire(path.join(homedir(), '.agents/dashboard/package.json'))
const { chromium } = require('playwright-core')
const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const out = path.resolve(process.argv[2] || path.join(here, 'shots'))
mkdirSync(out, { recursive: true })

// Matrix: fixture × level × width (no direction parameter: Direction B only)
const SHOTS = [
  // Normal fixture
  ...['normal'].flatMap(fixture =>
    [0, 1].flatMap(level => [
      [fixture, level, 1180],
      [fixture, level, 820], // narrow
    ])
  ),

  // Hundreds-of-nodes fixture
  ...['hundreds-of-nodes'].flatMap(fixture =>
    [0, 1].flatMap(level => [
      [fixture, level, 1180],
      [fixture, level, 820], // narrow
    ])
  ),
]

// The page loads its logic as ES modules from file://, which Chrome refuses without this flag.
const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--allow-file-access-from-files'] })
try {
  for (const [fixture, level, width] of SHOTS) {
    const page = await browser.newPage({ viewport: { width, height: 1200 }, deviceScaleFactor: 2 })
    const url = pathToFileURL(path.join(here, 'index.html')).href +
      `?fixture=${fixture}&level=${level}`
    await page.goto(url)
    await page.waitForFunction(() => window.__ready)

    const narrow = width < 900 ? '-narrow' : ''
    const file = path.join(out, `714-b-${fixture}-level${level}${narrow}.png`)
    await page.screenshot({ path: file, fullPage: true })
    await page.close()
    console.log(file)
  }
} finally {
  await browser.close()
}
