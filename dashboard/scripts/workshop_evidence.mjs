// Screenshot of the Workshop tab's Now view for PR evidence (marvin#1729). Renders `WorkshopNow` from sample data
// (scripts/workshop_sample.mjs: made-up tickets and PRs, a fixed clock, a memory store, so no real store, GitHub or
// network is touched), styles it with that checkout's own Tailwind build, and saves a PNG with headless Chromium.
//
//   node scripts/workshop_evidence.mjs --out shot.png [--app <dashboard dir>] [--scenario s.json] [--width 1100]
//
// --app: the dashboard folder whose code to render (a PR's worktree), default this one. Its node_modules must have
// vite, react and tailwindcss (a symlink to the main checkout's is fine).
// --scenario: JSON { "feed": {...extra feed fields}, "query": "search text", "store": {key: value} }.
// Effects don't run in a server render: parts that fetch on mount show their first, empty state.
import { createServer } from 'vite'
import { chromium } from 'playwright-core'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import path from 'node:path'
import fs from 'node:fs'
import os from 'node:os'
import { SAMPLE_NOW, sampleFeed, memoryStore } from './workshop_sample.mjs'

function args(argv) {
  const out = {}
  for (let i = 0; i < argv.length; i += 2) {
    const k = argv[i]
    if (!k?.startsWith('--') || argv[i + 1] == null) throw new Error(`bad argument: ${k}`)
    out[k.slice(2)] = argv[i + 1]
  }
  return out
}

const a = args(process.argv.slice(2))
if (!a.out) {
  console.error('usage: node scripts/workshop_evidence.mjs --out <png> [--app <dashboard dir>] [--scenario <json>] [--width 1100]')
  process.exit(1)
}
const app = path.resolve(a.app || path.resolve(import.meta.dirname, '..'))
const width = Number(a.width || 1100)
const scenario = a.scenario ? JSON.parse(fs.readFileSync(a.scenario, 'utf-8')) : {}

const vite = await createServer({ root: app, configFile: false, logLevel: 'error', appType: 'custom',
  server: { middlewareMode: true, hmr: false }, esbuild: { jsx: 'automatic' }, optimizeDeps: { noDiscovery: true },
  // node_modules may be a symlink to another checkout's: keep the packages to Node, so the view and this script share one React.
  resolve: { preserveSymlinks: true }, ssr: { external: true } })
let markup
try {
  const req = createRequire(path.join(app, 'package.json'))
  const { createElement } = req('react')
  const { renderToStaticMarkup } = req('react-dom/server')
  const { WorkshopNow } = await vite.ssrLoadModule('/src/components/WorkshopTab.jsx')
  const { buildNow } = await vite.ssrLoadModule('/src/lib/next_step.js')
  markup = renderToStaticMarkup(createElement(WorkshopNow, {
    feed: sampleFeed(buildNow, scenario.feed), onOpen: () => {}, onOpenMr: () => {}, onOpenTicket: () => {},
    now: SAMPLE_NOW, store: memoryStore(scenario.store), defaultQuery: scenario.query || ''
  }))
} finally {
  await vite.close()
}

const css = execFileSync(path.join(app, 'node_modules', '.bin', 'tailwindcss'), ['-c', 'tailwind.config.js', '-i', 'src/index.css'],
  { cwd: app, encoding: 'utf-8', stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 32 * 1024 * 1024 })
const page = `<!doctype html><html lang="en" class="dark"><head><meta charset="utf-8"><style>${css}</style></head>
<body class="bg-[#0f1117] text-white antialiased"><div id="shot" style="width:${width}px;padding:24px">${markup}</div></body></html>`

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

const browser = await chromium.launch({ executablePath: findChromium() })
try {
  const p = await browser.newPage({ viewport: { width: width + 48, height: 900 }, deviceScaleFactor: 2 })
  await p.setContent(page, { waitUntil: 'load' })
  fs.mkdirSync(path.dirname(path.resolve(a.out)), { recursive: true })
  await p.locator('#shot').screenshot({ path: a.out })
  console.log(`workshop_evidence: ${a.out} (${app})`)
} finally {
  await browser.close()
}
