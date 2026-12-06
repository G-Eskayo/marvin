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

// [name, hash, width, after (ms, for motion)]
const SHOTS = [
  // Chrome: fully redrawn (Decision A)
  ['01-chrome-a-normal-1440', 'scene=normal&chrome=a&overflow=scroll&close=hover', 1440],
  ['02-chrome-a-normal-860', 'scene=normal&chrome=a&overflow=scroll&close=hover', 860],
  ['03-chrome-a-normal-390', 'scene=normal&chrome=a&overflow=scroll&close=hover', 390],
  ['04-chrome-a-twenty-tabs-1440', 'scene=twenty&chrome=a&overflow=scroll&close=hover', 1440],
  ['05-chrome-a-long-name-860', 'scene=long&chrome=a&overflow=scroll&close=hover', 860],

  // Chrome: native inset (Decision B)
  ['06-chrome-b-normal-1440', 'scene=normal&chrome=b&overflow=scroll&close=hover', 1440],
  ['07-chrome-b-normal-860', 'scene=normal&chrome=b&overflow=scroll&close=hover', 860],
  ['08-chrome-b-normal-390', 'scene=normal&chrome=b&overflow=scroll&close=hover', 390],

  // Overflow: scroll with fade arrows (Decision A)
  ['09-overflow-scroll-twenty-1440', 'scene=twenty&chrome=a&overflow=scroll&close=hover', 1440],

  // Overflow: shrink (Decision B)
  ['10-overflow-shrink-twenty-1440', 'scene=twenty&chrome=a&overflow=shrink&close=hover', 1440],
  ['11-overflow-shrink-twenty-860', 'scene=twenty&chrome=a&overflow=shrink&close=hover', 860],

  // Overflow: menu (Decision C)
  ['12-overflow-menu-twenty-1440', 'scene=twenty&chrome=a&overflow=menu&close=hover', 1440],
  ['13-overflow-menu-twenty-860', 'scene=twenty&chrome=a&overflow=menu&close=hover', 860],

  // Close: on hover (Decision A)
  ['14-close-hover-1440', 'scene=normal&chrome=a&overflow=scroll&close=hover', 1440],
  ['15-close-hover-860', 'scene=normal&chrome=a&overflow=scroll&close=hover', 860],

  // Close: always visible (Decision B)
  ['16-close-always-1440', 'scene=normal&chrome=a&overflow=scroll&close=always', 1440],
  ['17-close-always-860', 'scene=normal&chrome=a&overflow=scroll&close=always', 860],

  // Edge cases
  ['18-deleted-file-860', 'scene=deleted&chrome=a&overflow=scroll&close=hover', 860],
  ['19-long-filename-1440', 'scene=long&chrome=a&overflow=scroll&close=hover', 1440],
  ['20-keyboard-focus-1440', 'scene=focus-ring&chrome=a&overflow=scroll&close=hover', 1440]
]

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
