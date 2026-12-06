/**
 * Hex-literal linter for dashboard/src (marvin#1489).
 * Scans for hardcoded hex colors and maintains a baseline of allowed exceptions.
 * Fails if new hex literals are found that aren't in the baseline.
 */
import fs from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'
import { dirname } from 'path'

const __dirname = dirname(fileURLToPath(import.meta.url))
const DASHBOARD_SRC = path.resolve(__dirname, '../src')
const BASELINE_FILE = path.resolve(__dirname, '.hex_literals_baseline.json')

// Match 3, 4, 6, or 8-digit hex colors (#abc, #abcd, #aabbcc, #aabbccdd, case-insensitive)
// Exclude common false positives: URL fragments, comment markers, etc.
const HEX_PATTERN = /#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})(?![\w-])/g

// Paths to exclude
const EXCLUDE_PATTERNS = [
  'node_modules',
  'dist',
  'build',
  '.next',
]

function isExcluded(filePath) {
  return EXCLUDE_PATTERNS.some(pattern => filePath.includes(pattern))
}

function normalizeHex(hex) {
  // Normalize to lowercase for consistent comparison
  return hex.toLowerCase()
}

function scanFile(filePath) {
  const content = fs.readFileSync(filePath, 'utf8')
  const matches = new Set()
  let match
  HEX_PATTERN.lastIndex = 0  // Reset regex state for each file
  while ((match = HEX_PATTERN.exec(content)) !== null) {
    // Skip URL fragments and other false positives by checking context
    const before = content[match.index - 1] || ''
    const isUrlFragment = before === ':' || before === '/'

    // Check if preceded by a valid color context (not an ID character)
    // Valid contexts: start of string, whitespace, quotes, parens, equals, colon
    const isValidContext = /[\s\(="\'\`:]/.test(before) || match.index === 0

    // Check if this match is on a comment line (after //)
    const lineStart = content.lastIndexOf('\n', match.index) + 1
    const lineBeforeMatch = content.substring(lineStart, match.index)
    const isInComment = lineBeforeMatch.includes('//')

    if (!isUrlFragment && isValidContext && !isInComment) {
      matches.add(normalizeHex(match[0]))
    }
  }
  return matches
}

function scanDirectory(dir) {
  const allHexes = new Set()
  const extensions = ['.js', '.jsx', '.css']

  function walk(current) {
    const files = fs.readdirSync(current)
    for (const file of files) {
      const filePath = path.join(current, file)
      const stat = fs.statSync(filePath)
      if (isExcluded(filePath)) {
        continue
      }
      if (stat.isDirectory()) {
        walk(filePath)
      } else if (extensions.some(ext => file.endsWith(ext))) {
        const hexes = scanFile(filePath)
        hexes.forEach(hex => allHexes.add(hex))
      }
    }
  }

  walk(dir)
  return Array.from(allHexes).sort()
}

function readBaseline() {
  if (fs.existsSync(BASELINE_FILE)) {
    return JSON.parse(fs.readFileSync(BASELINE_FILE, 'utf8')).hexes || []
  }
  return []
}

function saveBaseline(hexes) {
  fs.writeFileSync(BASELINE_FILE, JSON.stringify({ hexes: hexes.sort() }, null, 2) + '\n')
}

function compareWithBaseline(current, baseline) {
  const baselineSet = new Set(baseline)
  const new_hexes = current.filter(hex => !baselineSet.has(hex))
  const removed_hexes = baseline.filter(hex => !new Set(current).has(hex))
  return { new_hexes, removed_hexes }
}

export { scanDirectory, readBaseline, saveBaseline, compareWithBaseline, normalizeHex, scanFile }
