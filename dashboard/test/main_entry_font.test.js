import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'

const readSourceFile = (name) => readFileSync(path.join(import.meta.dirname, `../src/${name}`), 'utf-8')

describe('Font loading at app root', () => {
  it('main.jsx imports @fontsource/share-tech-mono', () => {
    const main = readSourceFile('main.jsx')
    expect(main).toContain("import '@fontsource/share-tech-mono/400.css'")
  })

  it('BootSequence.jsx does not import @fontsource/share-tech-mono', () => {
    const boot = readSourceFile('components/BootSequence.jsx')
    expect(boot).not.toContain("import '@fontsource/share-tech-mono")
  })

  it('ShowWindow.jsx does not import @fontsource/share-tech-mono', () => {
    const show = readSourceFile('components/ShowWindow.jsx')
    expect(show).not.toContain("import '@fontsource/share-tech-mono")
  })
})
