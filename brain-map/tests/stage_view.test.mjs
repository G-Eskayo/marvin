// Stage view redaction tests: safe demos and recordings without exposing node names.
//
// Tests that stage view mode redacts all data-derived names while keeping
// structural labels (categories, legend) visible. Names are redacted from:
// - Canvas labels (drawLabels)
// - Tooltips (.name, .plain, .desc)
// - Tray items
// - Selection note (#sel-name)
// - Code layer note (#code-name)
//
// Run: node --test brain-map/tests/stage_view.test.mjs   (regenerates index.html first)
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const MAP = path.resolve(HERE, '..')
const AGENTS = path.resolve(MAP, '..')
const { chromium } = createRequire(path.join(AGENTS, 'dashboard', 'package.json'))('playwright-core')

const STEP = 1000 / 24
const SETTLE = 24 // one second of frames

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

async function openMap({ stageView = false, file = 'index.html', query } = {}) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  const url = pathToFileURL(path.join(MAP, file)).href + (query ?? (stageView ? '?stage=1' : ''))
  await page.goto(url)
  await page.evaluate(() => window.__map.driveExternally())
  assert.deepEqual(errors, [], 'Page errors found')
  return page
}

const frames = (page, n) => page.evaluate(([n, step]) => {
  window.__t = window.__t || performance.now()
  for (let i = 0; i < n; i++) window.renderFrame((window.__t += step))
}, [n, STEP])

const m = (page, fn, arg) => page.evaluate(fn, arg)

test('stage view is off by default', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: false })
  const isStageView = await m(page, () => window.__map.stageView())
  assert.equal(isStageView, false, 'Stage view should be off by default')
  await page.close()
})

test('stage view is on with ?stage=1 URL parameter', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: true })
  const isStageView = await m(page, () => window.__map.stageView())
  assert.equal(isStageView, true, 'Stage view should be on with ?stage=1')
  await page.close()
})

test('setStageView() toggles stage view mode', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: false })

  let isOn = await m(page, () => window.__map.stageView())
  assert.equal(isOn, false, 'Should start off')

  await m(page, () => window.__map.setStageView(true))
  isOn = await m(page, () => window.__map.stageView())
  assert.equal(isOn, true, 'Should be on after setStageView(true)')

  await m(page, () => window.__map.setStageView(false))
  isOn = await m(page, () => window.__map.stageView())
  assert.equal(isOn, false, 'Should be off after setStageView(false)')

  await page.close()
})

test('canvas labels are redacted in stage view', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: false })

  // Render some frames to populate drawn labels
  await frames(page, SETTLE)
  let normalLabels = await m(page, () => window.__map.labels())

  // Filter to labels that are actually shown
  const shownNormalLabels = normalLabels.filter(l => l.shown && l.text)
  assert.ok(shownNormalLabels.length > 0, 'Should have visible labels when stage view is off')

  // Now enable stage view
  await m(page, () => window.__map.setStageView(true))
  await frames(page, SETTLE)
  let stageLabels = await m(page, () => window.__map.labels())

  // In stage view, all text should be empty
  const shownStageLabels = stageLabels.filter(l => l.shown && l.text)
  assert.equal(shownStageLabels.length, 0, 'All shown labels should be empty in stage view')

  await page.close()
})

test('tooltip names are redacted in stage view', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: false })

  // Get a node to hover over
  const nodes = await m(page, () => window.__map.nodes())
  if (nodes.length === 0) return t.skip('No nodes in test data')

  // Find the first node and get its screen position
  const firstNode = nodes[0]
  const canvasInfo = await page.evaluate((nodeId) => {
    const canvas = document.querySelector('canvas')
    const nodes = window.__map.nodes()
    const node = nodes.find(n => n.id === nodeId)
    if (!node || !canvas) return null
    const rect = canvas.getBoundingClientRect()
    return {
      x: rect.left + node.sx,
      y: rect.top + node.sy,
      name: node.name || node.id
    }
  }, firstNode.id)

  assert.ok(canvasInfo && canvasInfo.name, 'Should have a node with a name')

  // Test without stage view: hover over first node
  await frames(page, SETTLE)
  await page.mouse.move(canvasInfo.x, canvasInfo.y)
  await frames(page, 1) // One frame to process the hover

  // Verify tooltip is showing and has the node name
  const tooltipState = await page.evaluate(() => {
    const tooltip = document.querySelector('#tooltip')
    const tooltipName = tooltip?.querySelector('.name')
    return {
      visible: tooltip?.style.display !== 'none',
      name: tooltipName ? tooltipName.textContent : null
    }
  })

  assert.ok(tooltipState.visible, 'Tooltip should be visible when hovering a node')
  assert.equal(tooltipState.name, canvasInfo.name, 'Tooltip should show node name when stage view is off')

  // Enable stage view and check that tooltip names are redacted
  await m(page, () => window.__map.setStageView(true))
  await frames(page, SETTLE)

  // The tooltip should still be visible (we didn't move the mouse), but the name should be empty
  const stageTooltip = await page.evaluate(() => {
    const tooltipName = document.querySelector('#tooltip .name')
    return tooltipName ? tooltipName.textContent : null
  })

  assert.equal(stageTooltip, '', 'Tooltip .name should be empty in stage view')

  await page.close()
})

test('selection note (#sel-name) is redacted in stage view', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: false })

  // Get a node to select
  const nodes = await m(page, () => window.__map.nodes())
  if (nodes.length === 0) return t.skip('No nodes in test data')

  // Find the first node and get its screen position
  const firstNode = nodes[0]
  const canvasInfo = await page.evaluate((nodeId) => {
    const canvas = document.querySelector('canvas')
    const nodes = window.__map.nodes()
    const node = nodes.find(n => n.id === nodeId)
    if (!node || !canvas) return null
    const rect = canvas.getBoundingClientRect()
    return {
      x: rect.left + node.sx,
      y: rect.top + node.sy,
      name: node.name || node.id
    }
  }, firstNode.id)

  assert.ok(canvasInfo && canvasInfo.name, 'Should have a node with a name')

  // Select a node with stage view off by clicking on it
  await frames(page, SETTLE)
  await page.mouse.click(canvasInfo.x, canvasInfo.y)
  await frames(page, 1) // One frame to process the click

  // Check #sel-name before stage view is enabled
  const selState = await page.evaluate(() => {
    const el = document.querySelector('#sel-name')
    const container = document.querySelector('#selection-note')
    return {
      name: el ? el.textContent : '',
      visible: container?.classList?.contains('show') ?? false
    }
  })
  assert.ok(selState.visible, 'Selection note should be visible after clicking a node')
  assert.equal(selState.name, canvasInfo.name, 'Selection name should show node name when stage view is off')

  // Enable stage view and check that #sel-name is redacted
  await m(page, () => window.__map.setStageView(true))

  const stageSelName = await page.evaluate(() => {
    const el = document.querySelector('#sel-name')
    return el ? el.textContent : ''
  })

  assert.equal(stageSelName, '', '#sel-name should be empty in stage view')

  await page.close()
})

test('code layer note (#code-name) is redacted in stage view', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: false })

  // Find an openable node (one with code)
  const nodes = await m(page, () => window.__map.nodes())
  const openableNode = nodes.find(n => n.openable)

  if (!openableNode) return t.skip('No openable nodes in test data')

  // With stage view off, open the node
  await frames(page, SETTLE)
  await m(page, (nodeId) => window.__map.open(nodeId), openableNode.id)

  let openId = await m(page, () => window.__map.openId())
  assert.equal(openId, openableNode.id, 'Node should be open')

  // Check #code-name before stage view is enabled
  const normalCodeName = await page.evaluate(() => {
    const el = document.querySelector('#code-name')
    return el ? el.textContent : ''
  })
  assert.ok(normalCodeName, 'Code name should be visible when stage view is off')

  // Now enable stage view
  await m(page, () => window.__map.setStageView(true))

  // Check that #code-name is redacted
  const stageCodeName = await page.evaluate(() => {
    const el = document.querySelector('#code-name')
    return el ? el.textContent : ''
  })

  assert.equal(stageCodeName, '', '#code-name should be empty in stage view')

  await page.close()
})

test('category and legend labels remain visible in stage view', async (t) => {
  if (skipReason) return t.skip(skipReason)
  const page = await openMap({ stageView: true })

  // Legend rows are category/structural labels, not data-derived
  const legendRows = await m(page, () => window.__map.legendRows())

  // Even in stage view, structural legend labels should be there
  assert.ok(legendRows.length > 0, 'Legend rows should still be visible in stage view')

  // Legend rows contain category names like "Memory", "Quality", etc.
  const hasCategories = legendRows.some(row => /Memory|Quality|Research|Creation/.test(row))
  assert.ok(hasCategories, 'Should have recognizable category labels')

  await page.close()
})
