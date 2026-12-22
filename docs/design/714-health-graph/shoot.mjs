// Screenshots of the #714 Health graph mock-up, plus a one-file copy (health-graph.html) that opens from Finder.
//
//   node docs/design/714-health-graph/shoot.mjs <outDir>
//
// Needs Google Chrome; playwright-core comes from ~/.agents/dashboard/node_modules (no install in a worktree).
import { createRequire } from 'module'
import { mkdirSync, readFileSync, writeFileSync } from 'fs'
import { homedir } from 'os'
import path from 'path'
import { fileURLToPath, pathToFileURL } from 'url'

const here = path.dirname(fileURLToPath(import.meta.url))
const require = createRequire(path.join(homedir(), '.agents/dashboard/package.json'))
const { chromium } = require('playwright-core')
const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const out = path.resolve(process.argv[2] || path.join(here, 'shots'))
mkdirSync(out, { recursive: true })

// [name, what's open, width]
const SHOTS = [
  ['normal', 'fixture=normal', 1180], ['normal-narrow', 'fixture=normal', 820],
  ['module', 'fixture=normal&module=Code graph', 1180],
  ['failure', 'fixture=normal&module=Code graph&check=graph-rebuild', 1180], ['failure-narrow', 'fixture=normal&module=Code graph&check=graph-rebuild', 820],
  ['busy', 'fixture=hundreds-of-nodes', 1180], ['busy-narrow', 'fixture=hundreds-of-nodes', 820],
]

// One file with everything in it, to open from Finder.
const strip = (f) => readFileSync(path.join(here, f), 'utf8').replace(/^export /gm, '')
const page1 = readFileSync(path.join(here, 'index.html'), 'utf8').replace(/^import [\s\S]*?from '.*'\n/gm, '')
  .replace('<script type="module">\n', () => `<script type="module">\n${strip('sample_data.js')}\n${strip('health_graph_view.js')}\n`)
writeFileSync(path.join(out, 'health-graph.html'), page1)

// The page loads its logic as ES modules from file://, which Chrome refuses without this flag.
const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--allow-file-access-from-files'] })
try {
  for (const [name, open, width] of SHOTS) {
    const page = await browser.newPage({ viewport: { width, height: 700 }, deviceScaleFactor: 2 })
    await page.goto(encodeURI(`${pathToFileURL(path.join(out, 'health-graph.html')).href}?${open}`))
    await page.waitForFunction(() => window.__ready)
    const spill = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    if (spill > 0) throw new Error(`${name}: ${spill} px wider than the window`)
    const file = path.join(out, `health-graph-${name}.png`)
    await page.screenshot({ path: file, fullPage: true })
    await page.close()
    console.log(file)
  }
} finally {
  await browser.close()
}
