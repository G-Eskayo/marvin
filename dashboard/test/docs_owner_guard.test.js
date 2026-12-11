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
    { name: 'docs.js' },
    { name: 'docs_local.js' },
    { name: 'docs_search.js' },
    { name: 'docs_service.js' }
  ]

  // #1633 review: the hardcodes this PR removed were template strings (`G-Eskayo/${id}`), which a check for the quoted
  // literal never saw. Scan for the bare substring on every line, comments included.
  it.each(files)('$name does not mention G-Eskayo anywhere', ({ name }) => {
    const badLines = readSourceFile(name)
      .split('\n')
      .map((line, i) => ({ line, i: i + 1 }))
      .filter(({ line }) => line.includes('G-Eskayo'))
    expect(badLines, `${name} has G-Eskayo on lines: ${badLines.map((x) => x.i).join(', ')}`).toHaveLength(0)
  })

  it('docs.js, docs_local.js, docs_search.js, docs_service.js import owner from instance.js', () => {
    for (const name of ['docs.js', 'docs_local.js', 'docs_search.js', 'docs_service.js']) {
      const content = readSourceFile(name)
      expect(content, `${name} should import owner`).toContain("import { owner } from './instance.js'")
    }
  })
})
