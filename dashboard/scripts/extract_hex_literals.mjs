/* Extract hex color literals from the dashboard source for baseline freezing (marvin#1054, step 11). */
import { readFileSync, readdirSync } from 'fs'
import { join, relative } from 'path'

const HEX_PATTERN = /#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?/g
const __dirname = import.meta.url.replace('file://', '').replace(/\/[^/]*$/, '')
const DASHBOARD_SRC = join(__dirname, '..', 'src')

function extractHexLiterals(srcDir) {
  const baseline = {}

  function walk(dir) {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      if (entry.name.startsWith('.')) continue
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
          baseline[key] = true
        }
      }
    }
  }

  walk(srcDir)
  return baseline
}

const baseline = extractHexLiterals(DASHBOARD_SRC)
console.log(JSON.stringify(baseline, null, 2))
