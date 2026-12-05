/* Generate hex baseline for hex_lint.test.js. Run via: node dashboard/generate_baseline.js */
import { readFileSync, readdirSync, writeFileSync } from 'fs'
import { join, relative } from 'path'

const HEX_PATTERN = /#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?/g
const DASHBOARD_SRC = './src'
const baseline = {}

function walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name.startsWith('.')) continue
    const path = join(dir, entry.name)
    if (entry.isDirectory()) {
      if (entry.name !== 'node_modules' && entry.name !== 'vendor') walk(path)
    } else if (/\.(jsx?|css)$/.test(entry.name)) {
      const text = readFileSync(path, 'utf8')
      const relPath = relative(DASHBOARD_SRC, path)

      const matches = [...text.matchAll(HEX_PATTERN)]
      for (const m of matches) {
        const hex = m[0].toLowerCase()
        const key = `${relPath}:${hex}`
        baseline[key] = true
      }
    }
  }
}

walk(DASHBOARD_SRC)
const sorted = {}
Object.keys(baseline).sort().forEach(k => { sorted[k] = true })
writeFileSync('./test/fixtures/hex_baseline.json', JSON.stringify(sorted, null, 2) + '\n')
console.log('Generated baseline with', Object.keys(sorted).length, 'hex literals')
