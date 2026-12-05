/* Hex literal linting for the dashboard (marvin#1054, step 12).
   Extracted hex colors must match the frozen baseline to prevent colour drift from the unified palette. */
import { describe, it, expect } from 'vitest'
import { readFileSync, readdirSync } from 'fs'
import { join, relative } from 'path'

const HEX_PATTERN = /#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?/g
const DASHBOARD_SRC = new URL('../src', import.meta.url).pathname
const BASELINE = JSON.parse(readFileSync(new URL('./fixtures/hex_baseline.json', import.meta.url), 'utf8'))

function extractHexLiterals(srcDir) {
  const found = {}

  function walk(dir) {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      if (entry.name.startsWith('.')) return
      const path = join(dir, entry.name)
      if (entry.isDirectory()) {
        if (entry.name !== 'node_modules' && entry.name !== 'vendor') walk(path)
      } else if (/\.(jsx?|css)$/.test(entry.name)) {
        const text = readFileSync(path, 'utf8')
        const relPath = relative(srcDir, path)

        const matches = [...text.matchAll(HEX_PATTERN)]
        for (const m of matches) {
          const hex = m[0].toLowerCase()
          const key = `${relPath}:${hex}`
          found[key] = true
        }
      }
    }
  }

  walk(srcDir)
  return found
}

describe('hex literal linting', () => {
  it('all hex literals match the frozen baseline', () => {
    const found = extractHexLiterals(DASHBOARD_SRC)
    const extra = []

    for (const key of Object.keys(found)) {
      if (!BASELINE[key]) extra.push(key)
    }

    if (extra.length > 0) {
      throw new Error(
        `Hex literals not in baseline (add to fixtures/hex_baseline.json if intentional):\n` +
        extra.join('\n')
      )
    }
  })
})
