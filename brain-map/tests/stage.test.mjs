// Stage view redaction for demos and screen shares: hide ticket/file names, show only shapes and activity.
// Run: node --test brain-map/tests/stage.test.mjs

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

async function openMap({ stage = false, query } = {}) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  const q = query ?? (stage ? '?stage=1' : '')
  await page.goto(pathToFileURL(path.join(MAP, 'index.html')).href + q)
  await page.evaluate(() => window.__map.driveExternally())
  page.errors = errors
  return page
}

test('Stage view loads and responds to setStageView', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap()
  try {
    // Initial state: stage=false from default load
    const initialStage = await page.evaluate(() => window.__map.stageViewEnabled?.() ?? false)
    assert.strictEqual(initialStage, false, 'initially not in stage view')

    // Set stage view on
    await page.evaluate(() => window.setStageView(true))
    const stageOn = await page.evaluate(() => window.__map.stageViewEnabled?.() ?? false)
    assert.strictEqual(stageOn, true, 'setStageView(true) enables stage view')

    // Set stage view off
    await page.evaluate(() => window.setStageView(false))
    const stageOff = await page.evaluate(() => window.__map.stageViewEnabled?.() ?? false)
    assert.strictEqual(stageOff, false, 'setStageView(false) disables stage view')
  } finally {
    await page.close()
  }
})

test('?stage=1 query param enables stage view at load', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap({ stage: true })
  try {
    const stageOn = await page.evaluate(() => window.__map.stageViewEnabled?.() ?? false)
    assert.strictEqual(stageOn, true, '?stage=1 enables stage view at load time')
  } finally {
    await page.close()
  }
})

test('Stage view redacts tooltip text for nodes', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap({ stage: true })
  try {
    // Test that redactLabel is called with stage view enabled
    const redactedText = await page.evaluate(() => {
      // A memory node should redact to generic label
      const testNode = { name: 'ticket #123', cat: 'memory' }
      return window.__map.redactLabel?.(testNode.name, testNode.cat) ?? testNode.name
    })
    assert.strictEqual(redactedText, 'Skill', 'memory category nodes are redacted to Skill')
  } finally {
    await page.close()
  }
})

test('Stage view does not redact public project names but redacts private ones', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap({ stage: true })
  try {
    const publicLabel = await page.evaluate(() => {
      const testNode = { name: 'marvin', cat: 'projects', visibility: 'PUBLIC' }
      return window.__map.redactLabel?.(testNode.name, testNode.cat, testNode.visibility) ?? testNode.name
    })
    assert.strictEqual(publicLabel, 'marvin', 'public project names are not redacted')

    const privateLabel = await page.evaluate(() => {
      const testNode = { name: 'finance-os', cat: 'projects', visibility: 'PRIVATE' }
      return window.__map.redactLabel?.(testNode.name, testNode.cat, testNode.visibility) ?? testNode.name
    })
    assert.strictEqual(privateLabel, 'Project', 'private project names are redacted to Project (counter added for subsequent items)')
  } finally {
    await page.close()
  }
})

test('Stage view does not redact when disabled', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap({ stage: false })
  try {
    const label = await page.evaluate(() => {
      const testNode = { name: 'ticket #456', cat: 'memory' }
      return window.__map.redactLabel?.(testNode.name, testNode.cat) ?? testNode.name
    })
    assert.strictEqual(label, 'ticket #456', 'names are not redacted when stage view is off')
  } finally {
    await page.close()
  }
})

test('Tray labels are redacted in stage view', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap({ stage: true })
  try {
    // Test that tray labels use redacted text and don't show filenames
    const trayLabel = await page.evaluate(() => {
      // This would be called when building a tray item with undefined category
      const node = { name: 'ticket #789', id: 'node-123' }
      const filename = 'src/index.js'
      // In stage view with undefined category, should redact to generic "Item"
      return window.__map.buildTrayLabel?.(node, filename) ?? (node.name || node.id)
    })
    // Category is undefined, so it redacts to "Item" (generic fallback)
    assert.strictEqual(trayLabel, 'Item', 'tray label shows generic Item for undefined category')
    assert.strictEqual(trayLabel.includes('index.js'), false, 'tray label does not show filename in stage view')
  } finally {
    await page.close()
  }
})

test('Edge labels are redacted in stage view', async (t) => {
  if (skipReason) {
    t.skip(skipReason)
    return
  }

  const page = await openMap({ stage: true })
  try {
    const edgeLabel = await page.evaluate(() => {
      const filename = 'src/utils/helpers.js'
      // In stage view, edge labels should not show the filename
      return window.__map.buildEdgeLabel?.(filename) ?? ('touched ' + filename)
    })
    assert.strictEqual(edgeLabel, 'File touched', 'edge labels do not expose filenames in stage view')
  } finally {
    await page.close()
  }
})
