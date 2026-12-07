import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'

describe('hidden capture app wiring', () => {
  it('index.js imports hiddenCapture from capture_mode.js', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/import \{[^}]*hiddenCapture[^}]*\} from '\.\/capture_mode\.js'/)
  })

  it('app.dock?.hide() is called when hiddenCapture(process.env) is true', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/if \(hiddenCapture\(process\.env\)\)\s+app\.dock\?\.hide\(\)/)
  })

  it('createWindow computes hidden from hiddenCapture(process.env)', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/const hidden = hiddenCapture\(process\.env\)/)
  })

  it('paintWhenInitiallyHidden is conditionally added when hidden', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/\.\.\.\(hidden && \{[\s\S]*paintWhenInitiallyHidden:\s*true/)
  })

  it('backgroundThrottling: false is conditionally added in webPreferences when hidden', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/webPreferences:[\s\S]*\.\.\.\(hidden && \{[\s\S]*backgroundThrottling:\s*false/)
  })

  it('ready-to-show handler only calls mainWindow.show() if not hidden', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/mainWindow\.on\('ready-to-show'[\s\S]*if \(!hidden\)\s+mainWindow\.show\(\)/)
  })

  it('focusApp is a no-op when hiddenCapture(process.env) is true', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../electron/main/index.js'), 'utf8')
    expect(src).toMatch(/focusApp:\s+hiddenCapture\(process\.env\)\s*\?\s*\(\)\s*=>\s*\{\}\s*:\s*\(\)\s*=>\s+app\.focus\(\{/)
  })
})
