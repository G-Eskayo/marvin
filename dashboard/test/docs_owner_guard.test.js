import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const electronMainDir = path.join(__dirname, '..', 'electron', 'main')

function readSourceFile(name) {
  return readFileSync(path.join(electronMainDir, name), 'utf-8')
}

describe('docs owner guard: no hardcoded G-Eskayo', () => {
  const files = [
    { name: 'docs.js', should: false }, // should use owner() instead
    { name: 'docs_local.js', should: false }, // should use owner() instead
    { name: 'docs_search.js', should: false }, // should use owner() instead
    { name: 'docs_service.js', should: false } // should use owner() instead
  ]

  it.each(files)('$name does not contain hardcoded G-Eskayo literals', ({ name, should }) => {
    const content = readSourceFile(name)
    // Allow G-Eskayo in comments, but not in code
    const lines = content.split('\n')
    const badLines = lines
      .map((line, i) => ({ line, i: i + 1 }))
      .filter(({ line }) => {
        // Skip comment-only lines
        const trimmed = line.trim()
        if (trimmed.startsWith('//')) return false
        if (trimmed.startsWith('*')) return false
        // Look for the literal string in code (not in comments)
        return line.includes("'G-Eskayo'") || line.includes('"G-Eskayo"')
      })

    if (should) {
      expect(badLines.length).toBeGreaterThan(0)
    } else {
      expect(badLines, `${name} has hardcoded G-Eskayo on lines: ${badLines.map((x) => x.i).join(', ')}`).toHaveLength(0)
    }
  })

  it('docs.js, docs_local.js, docs_search.js, docs_service.js import owner from instance.js', () => {
    for (const name of ['docs.js', 'docs_local.js', 'docs_search.js', 'docs_service.js']) {
      const content = readSourceFile(name)
      expect(content, `${name} should import owner`).toContain("import { owner } from './instance.js'")
    }
  })
})
