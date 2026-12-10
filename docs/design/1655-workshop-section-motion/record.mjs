// Records the #1655 section-motion mock-up: each style (slide, liftAndLand, crossfadeTrace) at normal and Reduce Motion.
// The page renders each frame as a pure function of t, so this seeks t frame by frame and ffmpeg assembles it.
//
//   node docs/design/1655-workshop-section-motion/record.mjs [outDir]
//
// Needs Google Chrome and ffmpeg. playwright-core comes from dashboard/node_modules.
import { createRequire } from 'module'
import { mkdtempSync, mkdirSync, rmSync, existsSync } from 'fs'
import { execFileSync } from 'child_process'
import { tmpdir } from 'os'
import path from 'path'
import { fileURLToPath, pathToFileURL } from 'url'

const here = path.dirname(fileURLToPath(import.meta.url))
const require = createRequire(path.join(here, '../../../dashboard/package.json'))
const { chromium } = require('playwright-core')

const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const FPS = 25
const W = 1000
const H = 600
const out = path.resolve(process.argv[2] || path.join(here, 'media'))
const STYLES = ['slide', 'liftAndLand', 'crossfadeTrace']
const SCENARIO = 'simultaneous'

mkdirSync(out, { recursive: true })
const work = mkdtempSync(path.join(tmpdir(), 'section-motion-1655-'))
const ff = (...args) => execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', ...args], { stdio: 'inherit' })

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
try {
  const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 })

  // One variant → an MP4 of its frames. Returns [file, seconds].
  async function take(name, o) {
    const q = new URLSearchParams({ record: '1', ...o })
    await page.goto(pathToFileURL(path.join(here, 'index.html')).href + '?' + q)
    try {
      await page.waitForFunction(() => window.__proto?.ready, { timeout: 5000 })
    } catch (e) {
      console.error(`timeout waiting for ${name}: window.__proto.ready never set`)
      throw e
    }
    let total = 2000
    try {
      total = await page.evaluate(() => {
        const { frames, plan } = window.__proto.getCurrentFrames(0)
        return plan.total || 2000
      })
    } catch (e) {
      console.error(`error getting duration for ${name}: ${e.message}`)
    }
    const dir = path.join(work, name)
    mkdirSync(dir, { recursive: true })
    const frames = Math.ceil((total / 1000) * FPS) + 1
    const stage = await page.$('#stage')
    for (let i = 0; i < frames; i++) {
      const t = Math.min(total, (i * 1000) / FPS)
      try {
        await page.evaluate((t) => {
          if (!window.__proto?.render) throw new Error('window.__proto.render not defined')
          window.__proto.render(t)
        }, t)
      } catch (e) {
        console.error(`error rendering frame ${i} of ${name} at t=${t}: ${e.message}`)
        throw e
      }
      await stage.screenshot({ path: path.join(dir, `f${String(i).padStart(4, '0')}.png`) })
    }
    const mp4 = path.join(work, `${name}.mp4`)
    ff('-framerate', String(FPS), '-i', path.join(dir, 'f%04d.png'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '18', mp4)
    return [mp4, frames / FPS]
  }

  function gif(src, dest, width) {
    const pal = path.join(work, 'palette.png')
    ff('-i', src, '-vf', `fps=${FPS},scale=${width}:-1:flags=lanczos,palettegen=stats_mode=diff`, pal)
    ff('-i', src, '-i', pal, '-lavfi', `fps=${FPS},scale=${width}:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle`, dest)
  }

  for (const style of STYLES) {
    for (const reduced of ['0', '1']) {
      const name = `${style}-${reduced}`
      const [mp4, duration] = await take(name, { style, scenario: SCENARIO, reduced })
      // Copy MP4 from temp work dir to output
      const outputMp4 = path.join(out, `${name}.mp4`)
      execFileSync('cp', [mp4, outputMp4])
      // Also create a GIF
      const gifPath = path.join(out, `${name}.gif`)
      gif(mp4, gifPath, 1000)
      const motionLabel = reduced === '1' ? 'reduced' : 'normal'
      console.log(`${style} (${motionLabel}): ${duration.toFixed(1)} s`)
    }
  }
} finally {
  await browser.close()
  if (existsSync(work)) rmSync(work, { recursive: true, force: true })
}
