import { launch } from 'puppeteer'
import { writeFileSync } from 'fs'
import { join } from 'path'

const BASE_URL = 'http://localhost:3001'
const EVIDENCE_DIR = join(process.cwd(), 'docs', 'evidence', 'health-source')

const cases = [
  { name: 'fresh', overall: 'green', copy: { stale: false, ageS: 60, hostLabel: 'Mac mini', host: 'mac-mini-1' } },
  { name: 'stale-green', overall: 'green', copy: { stale: true, ageS: 1500, hostLabel: 'Mac mini', host: 'mac-mini-1' } },
  { name: 'grey-nodata', overall: 'grey', copy: { stale: false, ageS: null, hostLabel: null, host: null } },
  { name: 'legacy', overall: 'grey', copy: { stale: false, ageS: null, hostLabel: null, host: null, legacy: true } }
]

const viewports = [
  { width: 900, height: 600, name: '900px' },
  { width: 1440, height: 900, name: '1440px' }
]

async function captureScreenshots() {
  const browser = await launch({ headless: true })
  const page = await browser.newPage()

  for (const testCase of cases) {
    for (const viewport of viewports) {
      await page.setViewport(viewport)
      const url = `${BASE_URL}/?health=${testCase.name}`
      await page.goto(url, { waitUntil: 'networkidle2' })

      const filename = `health-${testCase.name}-${viewport.name}.png`
      const filepath = join(EVIDENCE_DIR, filename)
      await page.screenshot({ path: filepath })
      console.log(`Captured: ${filename}`)
    }
  }

  await browser.close()
}

captureScreenshots().catch(console.error)
