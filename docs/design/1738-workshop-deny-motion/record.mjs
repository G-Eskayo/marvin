// Records the #1738 deny-motion mock-up: each way of leaving with each section move, and Reduce Motion. The page renders
// each frame as a pure function of t, so this seeks t frame by frame and ffmpeg assembles an MP4 and a GIF per variant,
// plus a PNG still at `still` (ms) to show mid-motion where a GIF won't play.
//
//   node docs/design/1738-workshop-deny-motion/record.mjs <outDir>
//
// Needs Google Chrome and ffmpeg. playwright-core comes from dashboard/node_modules.
import { createRequire } from 'module'
import { mkdtempSync, mkdirSync, rmSync } from 'fs'
import { execFileSync } from 'child_process'
import { tmpdir } from 'os'
import path from 'path'
import { fileURLToPath, pathToFileURL } from 'url'

const here = path.dirname(fileURLToPath(import.meta.url))
const require = createRequire(path.join(here, '../../../dashboard/package.json'))
const { chromium } = require('playwright-core')

const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const FPS = 25
const HOLD = 600 // ms held on the first and last frame, so each loop of the GIF reads as before and after
const W = 1000
const H = 560
const out = process.argv[2]
if (!out) {
  console.error('usage: node docs/design/1738-workshop-deny-motion/record.mjs <outDir>')
  process.exit(1)
}
const VARIANTS = [
  { name: 'return-sweep-slide', option: 'returnSweep', arrival: 'slide', still: 330 },
  { name: 'return-sweep-lift-and-land', option: 'returnSweep', arrival: 'liftAndLand', still: 1200 },
  { name: 'return-sweep-crossfade-trace', option: 'returnSweep', arrival: 'crossfadeTrace', still: 880 },
  { name: 'rewind-slide', option: 'rewind', arrival: 'slide', still: 330 },
  { name: 'reduced-motion', option: 'returnSweep', arrival: 'slide', reduced: '1', still: 120 }
]

mkdirSync(out, { recursive: true })
const work = mkdtempSync(path.join(tmpdir(), 'deny-motion-1738-'))
const ff = (...args) => execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', ...args], { stdio: 'inherit' })

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
try {
  const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 })
  for (const v of VARIANTS) {
    const q = new URLSearchParams({ record: '1', option: v.option, arrival: v.arrival, reduced: v.reduced || '0' })
    await page.goto(pathToFileURL(path.join(here, 'index.html')).href + '?' + q)
    await page.waitForFunction(() => window.__proto?.ready, { timeout: 5000 })
    const total = await page.evaluate(() => window.__proto.total())
    const stage = await page.$('#stage')
    const dir = path.join(work, v.name)
    mkdirSync(dir, { recursive: true })
    const times = []
    for (let t = 0; t < HOLD; t += 1000 / FPS) times.push(0)
    for (let t = 0; t <= total; t += 1000 / FPS) times.push(t)
    for (let t = 0; t < HOLD; t += 1000 / FPS) times.push(total)
    for (let i = 0; i < times.length; i++) {
      await page.evaluate((t) => window.__proto.render(t), times[i])
      await stage.screenshot({ path: path.join(dir, `f${String(i).padStart(4, '0')}.png`) })
    }
    await page.evaluate((t) => window.__proto.render(t), v.still)
    await stage.screenshot({ path: path.join(out, `${v.name}.png`) })
    const mp4 = path.join(out, `${v.name}.mp4`)
    ff('-framerate', String(FPS), '-i', path.join(dir, 'f%04d.png'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '18', mp4)
    const pal = path.join(work, 'palette.png')
    ff('-i', mp4, '-vf', `fps=${FPS},scale=${W}:-1:flags=lanczos,palettegen=stats_mode=diff`, pal)
    ff('-i', mp4, '-i', pal, '-lavfi', `fps=${FPS},scale=${W}:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle`, path.join(out, `${v.name}.gif`))
    console.log(`${v.name}: ${(total / 1000).toFixed(2)} s of motion`)
  }
} finally {
  await browser.close()
  rmSync(work, { recursive: true, force: true })
}
