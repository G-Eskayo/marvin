import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'

// Guard: scan the four files for literal 'G-Eskayo' that must be removed.
// After the ownership refactor, 'G-Eskayo' should only appear in comments or in fallback comment text.
describe('ownership guard: G-Eskayo hardcoding scan (ADR 0071)', () => {
  const mainDir = path.join(import.meta.url.replace('file://', ''), '..', '..', 'electron', 'main')
  const files = [
    'docs.js',
    'docs_local.js',
    'docs_search.js',
    'docs_service.js'
  ]

  for (const file of files) {
    it(`${file}: no hardcoded G-Eskayo outside of comments and test data`, () => {
      const src = readFileSync(path.join(mainDir, file), 'utf-8')
      const lines = src.split('\n')
      const problematic = []

      for (let i = 0; i < lines.length; i++) {
        const line = lines[i]
        // Skip comment lines
        if (line.trim().startsWith('//')) continue
        // Skip lines that are entirely within a comment
        if (line.includes('/*') || line.includes('*/')) continue
        // Check for 'G-Eskayo' in code (not in comments)
        const codeOnly = line.split('//')[0] // remove inline comments
        if (codeOnly.includes('G-Eskayo')) {
          problematic.push({ line: i + 1, text: line })
        }
      }

      if (problematic.length > 0) {
        const msg = problematic.map((p) => `line ${p.line}: ${p.text}`).join('\n')
        expect.fail(`Found hardcoded G-Eskayo:\n${msg}`)
      }
    })
  }
})
