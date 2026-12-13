import { describe, it, expect, beforeAll, afterAll } from 'vitest'
import fs from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'
import { dirname } from 'path'
import { scanFile, normalizeHex, compareWithBaseline, scanDirectory, readBaseline } from './hex_literal_lint.js'

const __dirname = dirname(fileURLToPath(import.meta.url))
const TMP_DIR = path.resolve(__dirname, '.hex_test_tmp')

function createTestFile(name, content) {
  const filePath = path.join(TMP_DIR, name)
  fs.mkdirSync(TMP_DIR, { recursive: true })
  fs.writeFileSync(filePath, content)
  return filePath
}

function cleanup() {
  if (fs.existsSync(TMP_DIR)) {
    fs.rmSync(TMP_DIR, { recursive: true })
  }
}

describe('hex_literal_lint', () => {
  afterAll(() => cleanup())

  describe('scanner adversarial tests', () => {
    it('finds 6-digit hex literals', () => {
      const file = createTestFile('test.js', 'const color = "#f0b32a"')
      const hexes = scanFile(file)
      expect(hexes.has('#f0b32a')).toBe(true)
    })

    it('finds 3-digit hex literals', () => {
      const file = createTestFile('test2.js', 'const color = "#f0b"')
      const hexes = scanFile(file)
      expect(hexes.has('#f0b')).toBe(true)
    })

    it('normalizes hex to lowercase', () => {
      const file = createTestFile('test3.js', 'const color = "#F0B32A"')
      const hexes = scanFile(file)
      expect(hexes.has('#f0b32a')).toBe(true)
      expect(hexes.has('#F0B32A')).toBe(false)
    })

    it('does not false-positive on URL hash fragments', () => {
      const file = createTestFile('test4.js', 'const url = "http://example.com#section"')
      const hexes = scanFile(file)
      expect(hexes.size).toBe(0)
    })

    it('does not false-positive on path fragments', () => {
      const file = createTestFile('test5.js', 'const path = "/path/to#file"')
      const hexes = scanFile(file)
      expect(hexes.size).toBe(0)
    })

    it('does not false-positive on non-color strings ending in digits', () => {
      const file = createTestFile('test6.js', 'const id = "abc#123def"')
      const hexes = scanFile(file)
      expect(hexes.size).toBe(0)
    })

    it('handles CSS files with hex values', () => {
      const file = createTestFile('test.css', '.boot { color: #f0b32a; background: #000; }')
      const hexes = scanFile(file)
      expect(hexes.has('#f0b32a')).toBe(true)
      expect(hexes.has('#000')).toBe(true)
    })

    it('scans mixed content without false positives', () => {
      const content = `
        // Comment with #abc123 that is a hex ID not a color
        const primary = "#f0b32a";
        const dark = "#000";
        const link = "https://example.com#anchor";
      `
      const file = createTestFile('mixed.js', content)
      const hexes = scanFile(file)
      expect(hexes.has('#f0b32a')).toBe(true)
      expect(hexes.has('#000')).toBe(true)
      expect(hexes.size).toBe(2) // Only the color literals, not the URL fragment
    })
  })

  describe('hex normalization', () => {
    it('normalizes mixed-case hex to lowercase', () => {
      expect(normalizeHex('#F0B32A')).toBe('#f0b32a')
      expect(normalizeHex('#f0B32a')).toBe('#f0b32a')
      expect(normalizeHex('#000')).toBe('#000')
    })
  })

  describe('baseline comparison', () => {
    it('detects new hex literals', () => {
      const baseline = ['#f0b32a', '#000']
      const current = ['#f0b32a', '#000', '#ff645a']
      const { new_hexes, removed_hexes } = compareWithBaseline(current, baseline)
      expect(new_hexes).toContain('#ff645a')
      expect(removed_hexes).toHaveLength(0)
    })

    it('detects removed hex literals', () => {
      const baseline = ['#f0b32a', '#000', '#ff645a']
      const current = ['#f0b32a', '#000']
      const { new_hexes, removed_hexes } = compareWithBaseline(current, baseline)
      expect(removed_hexes).toContain('#ff645a')
      expect(new_hexes).toHaveLength(0)
    })

    it('detects both new and removed literals', () => {
      const baseline = ['#f0b32a', '#000']
      const current = ['#f0b32a', '#ff645a']
      const { new_hexes, removed_hexes } = compareWithBaseline(current, baseline)
      expect(new_hexes).toContain('#ff645a')
      expect(removed_hexes).toContain('#000')
    })

    it('reports no changes when lists are identical', () => {
      const baseline = ['#f0b32a', '#000']
      const current = ['#f0b32a', '#000']
      const { new_hexes, removed_hexes } = compareWithBaseline(current, baseline)
      expect(new_hexes).toHaveLength(0)
      expect(removed_hexes).toHaveLength(0)
    })
  })

  describe('contract tests', () => {
    it('scans all source files and returns hexes', () => {
      createTestFile('test_scan.js', 'color = "#abc123"')
      const file = path.join(TMP_DIR, 'test_scan.js')
      const hexes = scanFile(file)
      expect(hexes.size).toBeGreaterThan(0)
    })

    it('returns empty set when no hex literals found', () => {
      const file = createTestFile('no_colors.js', 'const x = 123')
      const hexes = scanFile(file)
      expect(hexes.size).toBe(0)
    })

    it('returns Set type for consistency', () => {
      const file = createTestFile('type_check.js', 'color = "#123"')
      const hexes = scanFile(file)
      expect(hexes).toBeInstanceOf(Set)
    })

    it('hex string always starts with # and is lowercase', () => {
      const file = createTestFile('format_check.js', 'color = "#F0B32A"')
      const hexes = scanFile(file)
      for (const hex of hexes) {
        expect(hex).toMatch(/^#[0-9a-f]{3,8}$/)
      }
    })

    it('scans dashboard/src against baseline (full contract)', () => {
      const srcDir = path.resolve(__dirname, '../src')
      const baseline = readBaseline()
      const current = scanDirectory(srcDir)
      const { new_hexes, removed_hexes } = compareWithBaseline(current, baseline)

      expect(new_hexes).toHaveLength(0)
      expect(removed_hexes).toHaveLength(0)
    })
  })
})
