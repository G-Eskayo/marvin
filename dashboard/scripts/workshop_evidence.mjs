// Screenshot of the Workshop tab's Now view for PR evidence (marvin#1729). Renders `WorkshopNow` in headless Chromium
// from sample data (scripts/workshop_sample.mjs: made-up tickets and PRs, a fixed clock, a memory store), with a
// stand-in `window.api` that answers from the scenario, so no real store, GitHub or network is touched. Styled by
// that checkout's own index.css (Tailwind), served by Vite from the checkout.
//
//   node scripts/workshop_evidence.mjs --out shot.png [--app <dashboard dir>] [--scenario s.json] [--width 1100]
//
// --app: the dashboard folder whose code to render (a PR's worktree), default this one. Its node_modules must have
//   vite, react and tailwindcss (a symlink to the main checkout's is fine).
// --scenario: JSON, every key optional:
//   "feed":  extra fields for the feed WorkshopNow gets (banners' data in "value", "failed", "helperTabs", ...)
//   "patch": {"prs": {"150": {...}}, "tickets": {"101": {...}}}: fields merged into sample items by number
//   "api":   {"health.status": {...}, "activity.helpers": {...}}: what window.api.<path>() resolves to; anything
//            not listed resolves to undefined. A call's result is also callable, so `off = api.x.on(cb); off()` works.
//   "query": text typed into the search box; "store": {key: value} for the view's saved state
import { createServer } from 'vite'
import { chromium } from 'playwright-core'
import path from 'node:path'
import fs from 'node:fs'
import os from 'node:os'

function args(argv) {
  const out = {}
  for (let i = 0; i < argv.length; i += 2) {
    const k = argv[i]
    if (!k?.startsWith('--') || argv[i + 1] == null) throw new Error(`bad argument: ${k}`)
    out[k.slice(2)] = argv[i + 1]
  }
  return out
}

// Playwright's pinned browser build may not be the one downloaded: take $MARVIN_CHROMIUM, else the newest headless
// shell or Chromium in Playwright's cache, else Playwright's own default.
function findChromium() {
  if (process.env.MARVIN_CHROMIUM) return process.env.MARVIN_CHROMIUM
  const cache = path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright')
  const dirs = fs.existsSync(cache) ? fs.readdirSync(cache) : []
  const newest = (prefix) => dirs.filter((d) => d.startsWith(prefix)).sort((x, y) => Number(y.split('-').pop()) - Number(x.split('-').pop()))
  const candidates = [
    ...newest('chromium_headless_shell-').flatMap((d) => ['chrome-headless-shell-mac-arm64', 'chrome-headless-shell-mac-x64', 'chrome-headless-shell-linux64']
      .map((sub) => path.join(cache, d, sub, 'chrome-headless-shell'))),
    ...newest('chromium-').flatMap((d) => ['chrome-mac-arm64', 'chrome-mac', 'chrome-mac-x64']
      .map((sub) => path.join(cache, d, sub, 'Chromium.app', 'Contents', 'MacOS', 'Chromium')))
  ]
  return candidates.find((c) => fs.existsSync(c))
}

const a = args(process.argv.slice(2))
if (!a.out) {
  console.error('usage: node scripts/workshop_evidence.mjs --out <png> [--app <dashboard dir>] [--scenario <json>] [--width 1100]')
  process.exit(1)
}
const app = path.resolve(a.app || path.resolve(import.meta.dirname, '..'))
const width = Number(a.width || 1100)
const scenario = a.scenario ? JSON.parse(fs.readFileSync(a.scenario, 'utf-8')) : {}
const sample = path.resolve(import.meta.dirname, 'workshop_sample.mjs')
const outPath = path.resolve(a.out)
process.chdir(app)          // Tailwind reads its content globs from the working folder: the checkout's own sources

const ENTRY = '/@workshop-evidence/entry.jsx'
const entry = `
import '/src/index.css'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { WorkshopNow } from '/src/components/WorkshopTab.jsx'
import { buildNow } from '/src/lib/next_step.js'
import { SAMPLE_NOW, sampleFeed, memoryStore } from '/@fs${sample}'
const sc = window.__SCENARIO__ || {}
const answer = (key) => {
  const value = (sc.api || {})[key]
  const f = () => {}
  f.then = (ok, bad) => Promise.resolve(value).then(ok, bad)
  f.catch = (bad) => Promise.resolve(value).catch(bad)
  return f
}
const api = (keys) => new Proxy(() => {}, {
  get: (_, k) => (k === 'then' ? undefined : api([...keys, String(k)])),
  apply: () => answer(keys.join('.'))
})
window.api = api([])
createRoot(document.getElementById('shot')).render(createElement(WorkshopNow, {
  feed: sampleFeed(buildNow, sc.feed, sc.patch), onOpen: () => {}, onOpenMr: () => {}, onOpenTicket: () => {},
  now: SAMPLE_NOW, store: memoryStore(sc.store), defaultQuery: sc.query || ''
}))
`
const page = `<!doctype html><html lang="en" class="dark"><head><meta charset="utf-8"></head>
<body class="bg-[#0f1117] text-white antialiased"><div id="shot" style="width:${width}px;padding:24px"></div>
<script>window.__SCENARIO__ = ${JSON.stringify(scenario).replace(/</g, '\\u003c')}</script>
<script type="module" src="${ENTRY}"></script></body></html>`

const vite = await createServer({
  root: app, configFile: false, logLevel: 'error', appType: 'custom',
  server: { port: 0, host: '127.0.0.1', hmr: false, fs: { allow: [app, path.dirname(sample), fs.realpathSync(path.join(app, 'node_modules'))] } },
  esbuild: { jsx: 'automatic' },
  resolve: { preserveSymlinks: true, alias: { '@components': path.join(app, 'src', 'components'), '@': path.join(app, 'src') } },  // as electron.vite.config's renderer
  optimizeDeps: { entries: [], include: ['react', 'react/jsx-runtime', 'react/jsx-dev-runtime', 'react-dom', 'react-dom/client'] },  // no app-wide scan; React pre-bundled
  plugins: [{
    name: 'workshop-evidence',
    resolveId: (id) => (id === ENTRY ? ENTRY : null),
    load: (id) => (id === ENTRY ? entry : null),
    configureServer(server) {                                   // returns nothing: a returned function is a post-hook
      server.middlewares.use((req, res, next) => {
        if (req.url !== '/evidence.html') return next()
        res.setHeader('Content-Type', 'text/html')
        res.end(page)
      })
    }
  }]
})
await vite.listen()
const url = `http://127.0.0.1:${vite.httpServer.address().port}/evidence.html`
const browser = await chromium.launch({ executablePath: findChromium() })
try {
  const p = await browser.newPage({ viewport: { width: width + 48, height: 900 }, deviceScaleFactor: 2 })
  const errors = []
  p.on('pageerror', (e) => errors.push(String(e)))
  await p.goto(url, { waitUntil: 'networkidle' })
  await p.waitForSelector('#shot [data-testid]', { timeout: 30_000 }).catch(() => {})
  await p.waitForTimeout(800)                                     // effects' answers land, then paint
  if (scenario.query) await p.fill('input[aria-label="Search Workshop items"]', scenario.query).catch(() => {})
  if (errors.length) throw new Error(`the page failed: ${errors.join('; ').slice(0, 400)}`)
  fs.mkdirSync(path.dirname(outPath), { recursive: true })
  await p.locator('#shot').screenshot({ path: outPath })
  console.log(`workshop_evidence: ${outPath} (${app})`)
} finally {
  await browser.close()
  await vite.close()
}
