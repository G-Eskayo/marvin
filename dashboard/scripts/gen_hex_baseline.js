import { fileURLToPath } from 'url'
import { dirname, resolve } from 'path'
import { scanDirectory } from '../test/hex_literal_lint.js'

const __dirname = dirname(fileURLToPath(import.meta.url))

const srcDir = resolve(__dirname, '../src')
const current = scanDirectory(srcDir)
const baseline = {
  "hexes": current
}
console.log(JSON.stringify(baseline, null, 2))
