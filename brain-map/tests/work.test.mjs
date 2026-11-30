// Body and Work (#854, a mock-up for review behind ?layout=work and the legend's layout row).
//
// Body is today's branches regrouped by Vitals region; Work is one node per project holding its workers (chat
// helpers, pipeline builders, spawned agents, the jobs serving it) and the files they touch. Gil, 2026-10-30: a worker
// shows only while it runs and leaves the moment it finishes cleanly; one that died stays red until a retry passes or
// it is dismissed from the tray. Labels: regions and projects, plus what is lit or red. The wallpaper shows the same
// layout and data. Links between the halves light only from real traffic (#843's rule). The default layout must
// stay exactly as it was.
//
// The ticket's break-it list: a worker whose project can't be found (Unassigned, never dropped), a project with 30
// workers, and 50 helpers starting and stopping in a minute. (0 and 42 projects: brain-map/tests/test_work_layout.py.)
//
// Run: node --test brain-map/tests/work.test.mjs   (regenerates index.html first)
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { readFileSync, writeFileSync, unlinkSync } from 'node:fs'
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const MAP = path.resolve(HERE, '..')
const AGENTS = path.resolve(MAP, '..')
const { chromium } = createRequire(path.join(AGENTS, 'dashboard', 'package.json'))('playwright-core')

const STEP = 1000 / 24
const SECOND = 24

let browser, skipReason
before(async () => {
  execFileSync(path.join(AGENTS, 'venv', 'bin', 'python'), [path.join(MAP, 'generate.py')], { stdio: 'ignore' })
  try {
    browser = await chromium.launch({ channel: 'chrome' })
  } catch (e) {
    skipReason = 'Google Chrome is not installed: ' + e.message.split('\n')[0]
  }
})
after(() => browser?.close())

async function openMap({ work = true, init, file = 'index.html', query } = {}) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  if (init) await page.addInitScript(init)
  await page.goto(pathToFileURL(path.join(MAP, file)).href + (query ?? (work ? '?layout=work' : '')))
  if (!/wallpaper=1/.test(query || '')) await page.evaluate(() => window.__map.driveExternally())
  page.errors = errors
  return page
}

const frames = (page, n) => page.evaluate(([n, step]) => {
  window.__t = window.__t || performance.now()
  for (let i = 0; i < n; i++) window.renderFrame((window.__t += step))
}, [n, STEP])
const m = (page, fn, arg) => page.evaluate(fn, arg)
const apply = (page, doc) => page.evaluate((doc) => window.__map.applyWork(doc), doc)
const nowS = () => Date.now() / 1000
const helperW = (id, project, extra = {}) => ({ id: `helper:${id}`, name: `helper ${id}`, kind: 'helper', state: 'running',
  project, agent: id, ended: null, desc: 'Chat helper: running', ...extra })

// A real project from the generated Work half (the catalog's own), and one that has a skill to touch.
async function aProject(page) {
  const projects = await m(page, () => window.__map.workProjects())
  const p = projects.find((x) => x.projectId)
  assert.ok(p, 'no project in the generated Work half')
  return p
}

test('the default layout is exactly today\'s: same trunks, no halves, and a layout row to switch', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ work: false })
  const data = JSON.parse(readFileSync(path.join(MAP, 'tree-data.json'), 'utf8'))
  assert.equal(await m(page, () => window.__map.layout()), 'today')
  assert.deepEqual((await m(page, () => window.__map.rootChildren())).map((c) => c.id), data.tree.children.map((c) => c.id))
  assert.equal(await m(page, () => window.__map.has('half:work')), false)
  const rows = await m(page, () => window.__map.legendRows())
  assert.ok(rows.some((r) => r.startsWith('layout') && r.endsWith('today')), rows.join(' | '))
  assert.deepEqual(page.errors, [])
  await page.close()
})

test('?layout=work shows Body by the Vitals regions and Work with the catalog\'s projects and Unassigned', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  assert.equal(await m(page, () => window.__map.layout()), 'work')
  assert.deepEqual((await m(page, () => window.__map.rootChildren())).map((c) => c.name), ['Body', 'Work'])
  const regions = (await m(page, () => window.__map.childrenOf('half:body'))).map((c) => c.name)
  assert.deepEqual(regions, ['Pipeline', 'GitHub', 'Code & tests', 'Skills & tools', 'Code sync', 'Producers', 'Energy', 'Body'])
  const work = JSON.parse(readFileSync(path.join(MAP, 'work.json'), 'utf8'))
  const projects = (await m(page, () => window.__map.workProjects())).map((p) => p.projectId)
  assert.deepEqual(projects, work.projects.map((p) => p.id).concat([null]))
  await frames(page, 2)
  assert.deepEqual(page.errors, [])
  await page.close()
})

test('a helper that starts appears under its project on the next read of work.json, and lights', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await frames(page, 1)
  await apply(page, { workers: [helperW('n1', p.projectId)] })
  await frames(page, 2)
  const w = (await m(page, () => window.__map.workers())).find((x) => x.id === 'helper:n1')
  assert.equal(w.parent, p.id)
  assert.ok(await m(page, () => window.__map.level('helper:n1')) > 0.3, 'a new worker does not light')
  await page.close()
})

test('the page reads work.json on its own activity tick: a new helper is on the map within seconds', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({
    init: () => {
      const real = window.fetch.bind(window)
      window.fetch = (url, opts) => String(url).includes('work.json')
        ? Promise.resolve(new Response(JSON.stringify({ workers: [{ id: 'helper:poll1', name: 'polled', kind: 'helper', state: 'running', project: null }] })))
        : real(url, opts)
    }
  })
  const deadline = Date.now() + 5000
  let found = false
  while (!found && Date.now() < deadline) {
    await page.waitForTimeout(250)
    found = (await m(page, () => window.__map.workers())).some((w) => w.id === 'helper:poll1')
  }
  assert.ok(found, 'the polled worker never appeared')
  await page.close()
})

test('a worker whose project cannot be found is under Unassigned, never dropped', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  await apply(page, { workers: [helperW('u1', null), helperW('u2', 'no-such-project'), { id: 'job:mystery', name: 'mystery', kind: 'job', state: 'idle', project: null }] })
  const ws = await m(page, () => window.__map.workers())
  for (const id of ['helper:u1', 'helper:u2', 'job:mystery']) assert.equal(ws.find((w) => w.id === id)?.parent, 'Unassigned', id)
  await page.close()
})

test('a worker that finishes cleanly leaves at once; one that died stays red until a retry passes', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [helperW('ok1', p.projectId), helperW('d1', p.projectId, { state: 'failed', ended: 1000 })] })
  assert.equal(await m(page, () => window.__map.failed('helper:d1')), true)
  // ok1 finished: work.json stops listing it. d1 is still listed, red, however long ago it died.
  await apply(page, { workers: [helperW('d1', p.projectId, { state: 'failed', ended: 1000 })] })
  assert.equal(await m(page, () => window.__map.has('helper:ok1')), false)
  assert.equal(await m(page, () => window.__map.failed('helper:d1')), true)
  // the retry runs: no longer red
  await apply(page, { workers: [helperW('d1', p.projectId)] })
  assert.equal(await m(page, () => window.__map.failed('helper:d1')), false)
  // and passes: gone
  await apply(page, { workers: [] })
  assert.equal(await m(page, () => window.__map.has('helper:d1')), false)
  await page.close()
})

test('a job shows only while it runs or after it failed, and leaves once work.json drops it', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  const job = (id, state) => ({ id: `job:${id}`, name: id, kind: 'job', state, project: p.projectId, ended: state === 'failed' ? 5 : null })
  await apply(page, { workers: [job('runs', 'running'), job('broke', 'failed')] })
  assert.ok(await m(page, () => window.__map.has('job:runs')))
  assert.equal(await m(page, () => window.__map.failed('job:broke')), true)
  await apply(page, { workers: [job('broke', 'failed')] })
  assert.equal(await m(page, () => window.__map.has('job:runs')), false)
  await page.close()
})

test('a dead worker tapped in the tray is dismissed: gone, and stays gone for that failure only', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  const dead = (ended) => ({ workers: [helperW('z1', p.projectId, { state: 'failed', ended })] })
  await apply(page, dead(1000))
  await frames(page, 2)
  await m(page, () => window.__map.openTray())
  await page.click('[data-dismiss="helper:z1"]')
  assert.equal(await m(page, () => window.__map.has('helper:z1')), false)
  await apply(page, dead(1000)) // the same failure, read again
  assert.equal(await m(page, () => window.__map.has('helper:z1')), false)
  await apply(page, dead(2000)) // it was retried and died again: a new failure shows
  assert.equal(await m(page, () => window.__map.failed('helper:z1')), true)
  assert.equal(await m(page, () => window.__map.dismiss('half:body')), false, 'only a red worker can be dismissed')
  await page.close()
})

test('a dismissal outlives a reload in the same browser', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } })
  const page = await ctx.newPage()
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  const doc = { workers: [helperW('r1', null, { state: 'failed', ended: 7 })] }
  await page.evaluate((d) => window.__map.applyWork(d), doc)
  assert.equal(await page.evaluate(() => window.__map.dismiss('helper:r1')), true)
  await page.reload()
  await page.evaluate((d) => window.__map.applyWork(d), doc)
  assert.equal(await page.evaluate(() => window.__map.has('helper:r1')), false)
  await ctx.close()
})

test('a project with 30 workers shows all 30 and still draws', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  const workers = Array.from({ length: 30 }, (_, i) => helperW(`t${i}`, p.projectId))
  await apply(page, { workers })
  await frames(page, 3 * SECOND)
  const under = (await m(page, () => window.__map.workers())).filter((w) => w.parent === p.id && w.id.startsWith('helper:t'))
  assert.equal(under.length, 30)
  assert.deepEqual(page.errors, [])
  await page.close()
})

test('worker churn: 50 helpers starting and stopping in a minute', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  const before = (await m(page, () => window.__map.workers())).length
  const live = new Map()
  for (let i = 0; i < 50; i++) {
    live.set(`c${i}`, helperW(`c${i}`, p.projectId))
    await apply(page, { workers: [...live.values()] })
    await frames(page, SECOND / 2)
    if (i >= 5) { live.delete(`c${i - 5}`); await apply(page, { workers: [...live.values()] }) }
    await frames(page, SECOND / 2)
  }
  const ws = (await m(page, () => window.__map.workers())).filter((w) => w.id.startsWith('helper:c'))
  assert.deepEqual(ws.map((w) => w.id).sort(), [...live.keys()].map((k) => `helper:${k}`).sort())
  await apply(page, { workers: [] })
  await frames(page, SECOND)
  assert.equal((await m(page, () => window.__map.workers())).filter((w) => w.kind !== 'job').length, 0)
  assert.ok((await m(page, () => window.__map.workers())).length <= before)
  assert.deepEqual(page.errors, [])
  await page.close()
})

test('a helper\'s own file touch: the worker lights, the file is a leaf under it, the link to the body part lights', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [helperW('x1', p.projectId)] })
  await frames(page, 60 * SECOND) // let the start light fade
  const owner = await m(page, () => window.__map.codeOwnerWithFile())
  assert.ok(owner, 'no node on the map owns a source file')
  await m(page, (f) => window.triggerActivity({ skill: 'MARVIN', tool: 'Read', ts: 1.8e9, agent: 'x1', file: f }), owner.file)
  await frames(page, 2)
  const leafId = `file:x1:${owner.file}`
  assert.ok(await m(page, (id) => window.__map.has(id), leafId), 'no file leaf under the worker')
  assert.equal((await m(page, (id) => window.__map.parentOf(id), leafId)), 'helper:x1')
  assert.ok(await m(page, () => window.__map.level('helper:x1')) > 0.3, 'the worker did not light')
  const links = await m(page, () => window.__map.links())
  assert.ok(links.some((l) => l.type === 'touches' && l.a === 'helper:x1' && l.level > 0), JSON.stringify(links))
  await page.close()
})

test('a helper event with no file lights the worker but no link', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [helperW('y1', p.projectId)] })
  await frames(page, 60 * SECOND)
  await m(page, () => window.triggerActivity({ skill: 'MARVIN', tool: 'Bash', ts: 1.8e9, agent: 'y1' }))
  await frames(page, 2)
  assert.ok(await m(page, () => window.__map.level('helper:y1')) > 0.3)
  assert.deepEqual((await m(page, () => window.__map.links())).filter((l) => l.a === 'helper:y1'), [])
  await page.close()
})

test('an event naming a helper that is not on the map draws nothing new', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const before = await m(page, () => window.__map.workers())
  await m(page, () => window.triggerActivity({ skill: 'MARVIN', tool: 'Read', ts: 1.8e9, agent: 'ghost', file: 'lib/x.py' }))
  await frames(page, 2)
  assert.deepEqual(await m(page, () => window.__map.workers()), before)
  assert.equal(await m(page, () => window.__map.has('file:ghost:lib/x.py')), false)
  await page.close()
})

test('a work.json worker can never take over a body part\'s id', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  await apply(page, { workers: [{ id: 'half:body', name: 'evil', kind: 'helper', state: 'failed', project: null }] })
  assert.deepEqual((await m(page, () => window.__map.rootChildren())).map((c) => c.name), ['Body', 'Work'])
  assert.equal(await m(page, () => window.__map.failed('half:body')), false)
  await page.close()
})

test('in the work layout, with nothing happening, nothing moves (running workers do not pulse on their own)', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [helperW('s1', p.projectId)] })
  await page.waitForTimeout(700) // grow-in and shrink-out run on the real clock (BIRTH_MS, DEATH_MS)
  await frames(page, 60 * SECOND)
  const a = await m(page, () => document.getElementById('c').toDataURL())
  await apply(page, { workers: [helperW('s1', p.projectId)] }) // the same state read again changes nothing
  await frames(page, 3 * SECOND)
  const b = await m(page, () => document.getElementById('c').toDataURL())
  assert.ok(a === b, 'the canvas changed with nothing happening')
  await page.close()
})

test('the legend\'s layout row switches between the two layouts', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ work: false })
  await Promise.all([page.waitForNavigation(), page.click('#layout-toggle')])
  assert.match(page.url(), /[?&]layout=work\b/)
  assert.equal(await m(page, () => window.__map.layout()), 'work')
  await Promise.all([page.waitForNavigation(), page.click('#layout-toggle')])
  assert.doesNotMatch(page.url(), /layout=work/)
  await page.close()
})

test('labels: with 300 nodes and 3 active, only regions, projects and the 3 are labelled; others on hover', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [] }) // nothing red
  const count = await m(page, () => window.__map.nodeCount())
  const filler = Array.from({ length: Math.max(0, 300 - count) }, (_, i) => helperW(`l${i}`, p.projectId))
  await apply(page, { workers: filler })
  await page.waitForTimeout(700) // grow-in runs on the real clock
  await frames(page, 60 * SECOND) // the new workers' start light has gone
  assert.ok(await m(page, () => window.__map.nodeCount()) >= 300)
  const fixed = (await m(page, () => window.__map.childrenOf('half:body'))).length + (await m(page, () => window.__map.workProjects())).length
  for (const a of ['l1', 'l2', 'l3']) await m(page, (a) => window.triggerActivity({ skill: 'MARVIN', tool: 'Bash', ts: 1.8e9, agent: a }), a)
  await frames(page, SECOND)
  const shown = (await m(page, () => window.__map.labels())).filter((l) => l.alpha > 0)
  assert.ok(shown.length <= fixed + 3, `${shown.length} labels drawn, limit ${fixed} + 3`)
  assert.ok(!shown.some((l) => l.text === 'helper l10'), 'an idle worker is labelled')
  const pos = (await m(page, () => window.__map.nodes())).find((n) => n.id === 'helper:l10')
  await page.mouse.move(pos.sx, pos.sy)
  await frames(page, SECOND)
  const under = await m(page, () => window.__map.hovered()) // the nearest part under the pointer
  assert.ok(under && under.startsWith('helper:l'), `hovering picked ${under}`)
  const name = 'helper ' + under.slice(7)
  assert.ok((await m(page, () => window.__map.labels())).some((l) => l.text === name && l.alpha > 0), 'no label on hover')
  await page.close()
})

test('everything in Work wears the Work hue and each region has its own', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [helperW('h1', p.projectId)] })
  assert.ok((await m(page, () => window.__map.workers())).every((w) => w.cat === 'work'))
  assert.equal(new Set((await m(page, () => window.__map.childrenOf('half:body'))).map((c) => c.cat)).size, 8)
  await page.close()
})

// ── parity: the wallpaper shows the same layout and data ──

test('the one layout setting drives the wallpaper too, and the hosts\' pushes keep it current', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const html = readFileSync(path.join(MAP, 'index.html'), 'utf8').replace('var DEFAULT_LAYOUT = "today";', 'var DEFAULT_LAYOUT = "work";')
  assert.match(html, /var DEFAULT_LAYOUT = "work";/)
  const file = 'index.layout-test.html'
  writeFileSync(path.join(MAP, file), html)
  try {
    const page = await openMap({ file, query: '?wallpaper=1' })
    assert.equal(await m(page, () => window.__map.layout()), 'work')
    await m(page, (doc) => window.applyWork(doc), { workers: [helperW('w1', null)] })
    assert.ok(await m(page, () => window.__map.has('helper:w1')))
    const data = JSON.parse(readFileSync(path.join(MAP, 'tree-data.json'), 'utf8'))
    await m(page, (d) => window.updateTreeData(d.tree, d.synapses, d.work), data)
    assert.deepEqual((await m(page, () => window.__map.rootChildren())).map((c) => c.name), ['Body', 'Work'])
    await m(page, (d) => window.updateTreeData(d.tree, d.synapses), data) // an older host: keep the Work layout
    assert.deepEqual((await m(page, () => window.__map.rootChildren())).map((c) => c.name), ['Body', 'Work'])
    assert.deepEqual(page.errors, [])
    await page.close()
    const today = await openMap({ file, query: '?layout=today' })
    assert.equal(await m(today, () => window.__map.layout()), 'today')
    await today.close()
  } finally {
    unlinkSync(path.join(MAP, file))
  }
})

// ── shape is a second cue for every kind of part (Gil, 2026-10-30, proposed for review) ──

test('each kind of part has its own shape: regions circles, projects diamonds, workers by kind, files dots', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const p = await aProject(page)
  await apply(page, { workers: [helperW('s-h', p.projectId), helperW('s-a', p.projectId, { kind: 'agent' }),
    { id: 'builder:o/r#1', name: '#1', kind: 'builder', state: 'running', project: p.projectId },
    { id: 'job:s-j', name: 's-j', kind: 'job', state: 'running', project: p.projectId }] })
  const owner = await m(page, () => window.__map.codeOwnerWithFile())
  await m(page, (f) => window.triggerActivity({ skill: 'MARVIN', tool: 'Read', ts: 1.8e9, agent: 's-h', file: f }), owner.file)
  await page.waitForTimeout(700)
  await frames(page, 2)
  const shape = (id) => m(page, (id) => window.__map.shapeOf(id), id)
  assert.equal(await shape('region:Pipeline'), 'circle')
  assert.equal(await shape(owner.node), 'circle')
  assert.equal(await shape(p.id), 'diamond')
  assert.equal(await shape('Unassigned'), 'diamond')
  assert.equal(await shape('helper:s-h'), 'triangle')
  assert.equal(await shape('helper:s-a'), 'triangle-dot')
  assert.equal(await shape('builder:o/r#1'), 'square')
  assert.equal(await shape('job:s-j'), 'hexagon')
  assert.equal(await shape(`file:s-h:${owner.file}`), 'dot')
  // the shape is what gets drawn: each one's drawn record carries it
  const drawn = Object.fromEntries((await m(page, () => window.__map.nodes())).map((n) => [n.id, n.shape]))
  assert.equal(drawn['builder:o/r#1'], 'square')
  assert.equal(await m(page, () => window.__map.layout()), 'work')
  await page.close()
})

test('shapes stay readable at 860 px: no project or worker is drawn smaller than 4 px', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await browser.newPage({ viewport: { width: 860, height: 900 } })
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  await page.evaluate(() => window.__map.driveExternally())
  const p = (await page.evaluate(() => window.__map.workProjects())).find((x) => x.projectId)
  await page.evaluate((d) => window.__map.applyWork(d), { workers: Array.from({ length: 12 }, (_, i) => ({ id: `helper:sz${i}`, name: 'x', kind: ['helper', 'agent', 'builder', 'job'][i % 4], state: 'running', project: p.projectId })) })
  await page.waitForTimeout(700)
  await frames(page, 2 * SECOND)
  const small = (await page.evaluate(() => window.__map.nodes())).filter((n) => n.shape !== 'circle' && n.shape !== 'dot' && n.r < 4)
  assert.deepEqual(small, [])
  await page.close()
})

test('the default layout draws every node as a circle, as before', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ work: false })
  await frames(page, 2)
  assert.ok((await m(page, () => window.__map.nodes())).every((n) => n.shape === undefined || n.shape === 'circle'))
  await page.close()
})

// ── grey states: producers quiet for > quiet_s ────────────────────────────────

test('applyWork handles grey state for jobs', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const proj = await aProject(page)
  await apply(page, { workers: [{ id: 'job:test-job', name: 'test-job', kind: 'job', state: 'grey', project: proj.projectId, ended: nowS() - 100, desc: 'not hearing from it · 100s ago' }] })
  const workers = await m(page, () => window.__map.workers())
  const job = workers.find((w) => w.id === 'job:test-job')
  assert.equal(job.state, 'grey')
  await frames(page, 2)
  assert.deepEqual(page.errors, [])
  await page.close()
})

test('grey worker node is colored distinctly from running and failed', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const proj = await aProject(page)
  await apply(page, {
    workers: [
      { id: 'job:running', name: 'running', kind: 'job', state: 'running', project: proj.projectId, ended: null },
      { id: 'job:failed', name: 'failed', kind: 'job', state: 'failed', project: proj.projectId, ended: nowS() },
      { id: 'job:grey', name: 'grey', kind: 'job', state: 'grey', project: proj.projectId, ended: nowS() - 500 }
    ]
  })
  await frames(page, 2)
  const nodes = await m(page, () => window.__map.nodes())
  const runningNode = nodes.find((n) => n.id === 'job:running')
  const failedNode = nodes.find((n) => n.id === 'job:failed')
  const greyNode = nodes.find((n) => n.id === 'job:grey')
  assert.ok(runningNode && failedNode && greyNode)
  // Colors should be different (this is a visual check; the actual color is in the render)
  assert.notEqual(runningNode.c, failedNode.c)
  assert.notEqual(greyNode.c, runningNode.c)
  await page.close()
})

test('producers list arms producer timeouts', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const ctx = await browser.newContext()
  const page = await ctx.newPage({ viewport: { width: 1280, height: 800 } })
  // Install clock before navigation so timers are under control
  await page.clock.install()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  await page.evaluate(() => window.__map.driveExternally())

  const proj = await aProject(page)
  const now = Math.floor(Date.now() / 1000)

  // Apply work with a producer that hasn't sent a signal for 100 seconds
  // quiet_s is 1000 (1000 seconds), so it won't be grey yet
  await apply(page, {
    workers: [],
    producers: [
      { id: 'job:calm-job', name: 'calm-job', project: proj.projectId, last_seen: now - 100, quiet_s: 1000 }
    ]
  })

  // Producer shouldn't be drawn yet (still within quiet window)
  let workers = await m(page, () => window.__map.workers())
  assert.equal(workers.find((w) => w.id === 'job:calm-job'), undefined, 'producer should not be drawn yet')

  // Advance time by 905 seconds so total age = 100 + 905 = 1005s > 1000s (quiet_s)
  // The timeout should have been set for (1000 - 100) * 1000 = 900000ms = 900s
  // So advancing by 905s will fire it
  await page.clock.fastForward(905 * 1000)

  // Render frames to process the timeout callback
  await frames(page, 2)

  // Now the producer should be drawn as a grey worker
  workers = await m(page, () => window.__map.workers())
  const greyProducer = workers.find((w) => w.id === 'job:calm-job')
  assert.ok(greyProducer, 'producer should be drawn as grey worker after timeout')
  assert.equal(greyProducer.state, 'grey', 'producer should have grey state')

  assert.deepEqual(errors, [])
  await ctx.close()
})

test('listening banner shows when feed is dead', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const ctx = await browser.newContext()
  const page = await ctx.newPage({ viewport: { width: 1280, height: 800 } })
  // Install clock before navigation so timers are under control
  await page.clock.install()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  await page.evaluate(() => window.__map.driveExternally())

  const now = Math.floor(Date.now() / 1000)

  // Apply work and arm the listening deadline (600 second timeout)
  await apply(page, { generated_at: now, workers: [], producers: [] })

  // Listening banner should not be dead initially
  let listening = await m(page, () => window.__map.listening())
  assert.equal(listening.dead, false, 'listening banner should not be dead initially')

  // Advance time by 601 seconds to exceed the 600s feed deadline
  await page.clock.fastForward(601 * 1000)

  // Render frames to process any pending work
  await frames(page, 2)

  // Now check if the banner shows
  listening = await m(page, () => window.__map.listening())
  assert.equal(listening.dead, true, 'listening banner should be dead after deadline passes')
  assert.ok(listening.age, 'listening banner should show age when dead')

  assert.deepEqual(errors, [])
  await ctx.close()
})

test('listening banner clears on new work.json with newer generated_at', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const ctx = await browser.newContext()
  const page = await ctx.newPage({ viewport: { width: 1280, height: 800 } })
  // Install clock before navigation
  await page.clock.install()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))

  // Intercept fetch before navigation
  await page.route('**/work.json*', (route) => {
    route.abort('blockedbyclient')
  })

  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  await page.evaluate(() => window.__map.driveExternally())

  const now = Math.floor(Date.now() / 1000)

  // Apply first work doc with a timestamp
  await apply(page, { generated_at: now, workers: [], producers: [] })

  let listening = await m(page, () => window.__map.listening())
  assert.equal(listening.dead, false, 'listening banner should be clear initially')

  // Advance time by 605 seconds to pass the 600s deadline
  await page.clock.fastForward(605 * 1000)

  // Now apply the same generated_at again (no change)
  await apply(page, { generated_at: now, workers: [], producers: [] })

  // Banner should still be dead (didn't rearm because generated_at is not newer)
  listening = await m(page, () => window.__map.listening())
  assert.equal(listening.dead, true, 'listening banner should be dead (no newer data)')

  // Now apply with a newer generated_at
  await apply(page, { generated_at: now + 1, workers: [], producers: [] })

  // Banner should be cleared now
  listening = await m(page, () => window.__map.listening())
  assert.equal(listening.dead, false, 'listening banner should be clear after newer generated_at')

  assert.deepEqual(errors, [])
  await ctx.close()
})

test('window.__map.listening() returns feed-dead state', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const listening = await m(page, () => window.__map.listening())
  assert.ok(typeof listening === 'object')
  assert.ok('dead' in listening)
  assert.equal(typeof listening.dead, 'boolean')
  await page.close()
})

test('window.__map.workers() includes grey state', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const proj = await aProject(page)
  await apply(page, {
    workers: [
      { id: 'job:grey-test', name: 'grey-test', kind: 'job', state: 'grey', project: proj.projectId, ended: nowS() }
    ]
  })
  const workers = await m(page, () => window.__map.workers())
  const greyWorker = workers.find((w) => w.id === 'job:grey-test')
  assert.equal(greyWorker.state, 'grey')
  await page.close()
})

test('synthetic grey producer nodes do not flicker on subsequent polls', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const ctx = await browser.newContext()
  const page = await ctx.newPage({ viewport: { width: 1280, height: 800 } })
  await page.clock.install()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  await page.evaluate(() => window.__map.driveExternally())

  const proj = await aProject(page)
  const now = Math.floor(Date.now() / 1000)

  // Apply producer that will go grey after 100 seconds
  await apply(page, {
    workers: [],
    producers: [
      { id: 'job:stable', name: 'stable', project: proj.projectId, last_seen: now - 150, quiet_s: 100 }
    ]
  })

  // Fast forward past the deadline so grey node is created
  await page.clock.fastForward(1000)
  await frames(page, 2)

  // Count initial nodes
  let nodesBefore = await m(page, () => window.__map.nodes())
  const greyNodeId = 'job:stable'
  let greyCount = nodesBefore.filter((n) => n.id === greyNodeId).length
  assert.equal(greyCount, 1, 'grey node should be drawn exactly once')

  // Apply the same producer again (simulating a poll)
  await apply(page, {
    workers: [],
    producers: [
      { id: 'job:stable', name: 'stable', project: proj.projectId, last_seen: now - 150, quiet_s: 100 }
    ]
  })

  await frames(page, 2)

  // Count nodes again - grey node should still be exactly one
  let nodesAfter = await m(page, () => window.__map.nodes())
  greyCount = nodesAfter.filter((n) => n.id === greyNodeId).length
  assert.equal(greyCount, 1, 'grey node should not be duplicated on re-poll')

  assert.deepEqual(errors, [])
  await ctx.close()
})

test('synthetic grey producer nodes are assigned to their declared project, not Unassigned', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const ctx = await browser.newContext()
  const page = await ctx.newPage({ viewport: { width: 1280, height: 800 } })
  await page.clock.install()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + '?layout=work')
  await page.evaluate(() => window.__map.driveExternally())

  const proj = await aProject(page)
  const now = Math.floor(Date.now() / 1000)

  // Apply producer that will go grey after 100 seconds
  await apply(page, {
    workers: [],
    producers: [
      { id: 'job:assigned', name: 'assigned', project: proj.projectId, last_seen: now - 150, quiet_s: 100 }
    ]
  })

  // Fast forward past deadline
  await page.clock.fastForward(1000)
  await frames(page, 2)

  // Check that the grey node is under the correct project
  let workers = await m(page, () => window.__map.workers())
  let greyWorker = workers.find((w) => w.id === 'job:assigned')
  assert.ok(greyWorker, 'grey worker should exist')
  assert.equal(greyWorker.parent, proj.id, 'grey worker should be under the correct project, not Unassigned')

  assert.deepEqual(errors, [])
  await ctx.close()
})

test('failed worker clears red state when a pass comes through', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap()
  const proj = await aProject(page)

  // Create a failed worker
  await apply(page, {
    workers: [
      { id: 'job:fail-then-pass', name: 'fail-then-pass', kind: 'job', state: 'failed', project: proj.projectId, ended: nowS() }
    ]
  })

  // Verify it's marked as failed
  assert.equal(await m(page, () => window.__map.failed('job:fail-then-pass')), true)

  // Send a grey state (non-failed)
  await apply(page, {
    workers: [
      { id: 'job:fail-then-pass', name: 'fail-then-pass', kind: 'job', state: 'grey', project: proj.projectId, ended: nowS() - 100 }
    ]
  })

  // Verify red state is cleared
  assert.equal(await m(page, () => window.__map.failed('job:fail-then-pass')), false, 'failed state should clear on grey')

  // Now send a running state
  await apply(page, {
    workers: [
      { id: 'job:fail-then-pass', name: 'fail-then-pass', kind: 'job', state: 'running', project: proj.projectId, ended: null }
    ]
  })

  // Still not red
  assert.equal(await m(page, () => window.__map.failed('job:fail-then-pass')), false, 'failed state should stay cleared')

  await page.close()
})
