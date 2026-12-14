// Screenshots of the #714 Health graph mock-up: every direction, fixture, drill-down level,
// and narrow width (< 900px). Reuses 847's playwright-core/Chrome-env pattern.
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

// Matrix: direction × fixture × level × width
const SHOTS = [
  // Direction A: Graph + Clustering
  ...['normal', 'hundreds-of-nodes', 'all-red', 'empty'].flatMap(fixture =>
    [0, 1, 2, 3].flatMap(level => [
      ['a', fixture, level, 1180],
      ['a', fixture, level, 820], // narrow
    ])
  ),

  // Direction B: Hierarchical Tree
  ...['normal', 'repeat-failures', 'stale'].flatMap(fixture =>
    [0, 1, 2].flatMap(level => [
      ['b', fixture, level, 1180],
      ['b', fixture, level, 820],
    ])
  ),

  // Direction C: Timeline
  ...['normal', 'malformed-record', 'missing-source'].flatMap(fixture =>
    [0, 1, 2].flatMap(level => [
      ['c', fixture, level, 1180],
      ['c', fixture, level, 820],
    ])
  ),
]

// The page loads its logic as ES modules from file://, which Chrome refuses without this flag.
const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--allow-file-access-from-files'] })
try {
  for (const [direction, fixture, level, width] of SHOTS) {
    const page = await browser.newPage({ viewport: { width, height: 1200 }, deviceScaleFactor: 2 })
    const url = pathToFileURL(path.join(here, 'index.html')).href +
      `?direction=${direction}&fixture=${fixture}&level=${level}`
    await page.goto(url)
    await page.waitForFunction(() => window.__ready)

    const narrow = width < 900 ? '-narrow' : ''
    const file = path.join(out, `714-${direction}-${fixture}-level${level}${narrow}.png`)
    await page.screenshot({ path: file, fullPage: true })
    await page.close()
    console.log(file)
  }
} finally {
  await browser.close()
}
