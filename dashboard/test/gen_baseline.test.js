import { describe, it, expect } from 'vitest'
import { fileURLToPath } from 'url'
import { dirname, resolve } from 'path'
import { scanDirectory } from './hex_literal_lint.js'

const __dirname = dirname(fileURLToPath(import.meta.url))

describe('generate baseline', () => {
  it('shows all hexes found', () => {
    const srcDir = resolve(__dirname, '../src')
    const current = scanDirectory(srcDir)
    const baseline = {
      "hexes": current
    }
    console.log(JSON.stringify(baseline, null, 2))
    expect(current.length).toBeGreaterThan(0)
  })
})
