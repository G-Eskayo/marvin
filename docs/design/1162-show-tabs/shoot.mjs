// Screenshots of the #1162 Show Tabs mock-up, at 1440, 860 and phone width (the owner views mock-ups narrow on the Mini).
//
//   node docs/design/1162-show-tabs/shoot.mjs <outDir>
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

// Built, not hand-listed, so nothing is skipped and nothing is shot twice:
//  - every Decision option at all three widths, in the scene that shows it (others at their defaults),
//  - every scene at 860 and 390 with the defaults,
// and any (hash, width) already taken is dropped.
const WIDTHS = [1440, 860, 390]
const DEFAULTS = { chrome: 'a', overflow: 'scroll', close: 'hover' }
const DECISIONS = {
  chrome: { values: ['a', 'b'], scene: 'normal' },
  overflow: { values: ['scroll', 'shrink', 'menu'], scene: 'twenty' },
  close: { values: ['hover', 'always'], scene: 'normal' }
}
const SCENES = ['normal', 'twenty', 'duplicate', 'deleted', 'loading', 'long', 'focus-ring']
const hashOf = (scene, d) => `scene=${scene}&chrome=${d.chrome}&overflow=${d.overflow}&close=${d.close}`
const SHOTS = []
const seen = new Set()
const add = (label, hash, width) => {
  const key = `${hash}@${width}`
  if (seen.has(key)) return
  seen.add(key)
  SHOTS.push([`${String(SHOTS.length + 1).padStart(2, '0')}-${label}-${width}`, hash, width])
}
for (const [name, { values, scene }] of Object.entries(DECISIONS)) {
  for (const v of values) for (const w of WIDTHS) add(`${name}-${v}-${scene}`, hashOf(scene, { ...DEFAULTS, [name]: v }), w)
}
for (const scene of SCENES) for (const w of [860, 390]) add(`scene-${scene}`, hashOf(scene, DEFAULTS), w)

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
try {
  for (const [name, hash, width, wait = 0] of SHOTS) {
    const page = await browser.newPage({ viewport: { width, height: 900 }, deviceScaleFactor: 2 })
    await page.goto(pathToFileURL(path.join(here, 'index.html')).href + `#${hash}`)
    await page.waitForFunction(() => window.__ready)
    await page.evaluate(() => document.fonts.ready)
    if (wait) await page.waitForTimeout(wait)
    const scroll = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    if (scroll > 0) console.warn(`${name}: scrolls sideways by ${scroll}px`)
    const file = path.join(out, `${name}.png`)
    await page.screenshot({ path: file, fullPage: true })
    await page.close()
    console.log(file)
  }
} finally {
  await browser.close()
}
