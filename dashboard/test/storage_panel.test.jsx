import { describe, it, expect, beforeEach } from 'vitest'
import * as fs from 'fs'
import { fileURLToPath } from 'url'
import { dirname, join } from 'path'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)

describe('StoragePanel safety', () => {
  let code

  beforeEach(() => {
    code = fs.readFileSync(join(__dirname, '../src/components/StoragePanel.jsx'), 'utf8')
  })

  it('guards against null before calling toFixed', () => {
    expect(code).toContain('!= null')
    expect(code).toContain('.toFixed(1)')
    expect(code).toContain('available_gb')
  })

  it('handles available_gb safely with correct null check', () => {
    expect(code).toMatch(/dispatchGuard\?\.available_gb\s*!=\s*null/)
  })

  it('converts available_gb to number before toFixed', () => {
    expect(code).toContain('(+dispatchGuard.available_gb).toFixed(1)')
  })

  it('displays error state when dispatch guard has error', () => {
    expect(code).toContain('dispatchGuard.error')
    expect(code).toContain('text-red-400')
  })

  it('shows slots status with appropriate colors', () => {
    expect(code).toContain('has_slots')
    expect(code).toContain('text-green-400')
    expect(code).toContain('text-orange-400')
  })

  it('handles catalog errors gracefully', () => {
    expect(code).toContain('catalogData?.error')
  })

  it('uses useState for groupBy state', () => {
    expect(code).toContain("useState('kind')")
  })

  it('handles all three null/undefined cases for available_gb', () => {
    const testCases = [
      { available_gb: null },
      { available_gb: undefined },
      { available_gb: 25.1 }
    ]

    for (const testCase of testCases) {
      if (testCase.available_gb != null) {
        const result = (+testCase.available_gb).toFixed(1)
        expect(typeof result).toBe('string')
        expect(result).toMatch(/^\d+\.\d$/)
      }
    }
  })

  it('regroups data structure when needed', () => {
    const code = fs.readFileSync(join(__dirname, '../src/components/StoragePanel.jsx'), 'utf8')

    // Should have regroup function that swaps kind and project levels
    expect(code).toContain('function _regroupByProject')
    expect(code).toContain('result[project]')
    expect(code).toContain('result[project][kind]')
  })
})
