import { describe, it, expect } from 'vitest'
import { PARITY_CHECKLIST, uncoveredRows } from '../src/lib/workshop_parity_checklist.js'

describe('workshop_parity_checklist (#864)', () => {
  it('test #11: PARITY_CHECKLIST has all required fields for each row', () => {
    for (const row of PARITY_CHECKLIST) {
      expect(row).toHaveProperty('capability')
      expect(row).toHaveProperty('from')
      expect(typeof row.capability).toBe('string')
      expect(typeof row.from).toBe('string')
      // Each row must have exactly one of home or expectedMissing
      const hasHome = 'home' in row
      const hasExpectedMissing = 'expectedMissing' in row
      expect(hasHome || hasExpectedMissing).toBe(true)
      expect(hasHome && hasExpectedMissing).toBe(false)
    }
  })

  it('test #12: uncoveredRows returns only rows with expectedMissing', () => {
    const uncovered = uncoveredRows()
    expect(uncovered.length).toBeGreaterThan(0)
    for (const row of uncovered) {
      expect(row.expectedMissing).toBeTruthy()
      expect(row.home).toBeUndefined()
    }
  })

  it('test #13: PARITY_CHECKLIST covers major capabilities', () => {
    const capabilities = PARITY_CHECKLIST.map((r) => r.capability)
    expect(capabilities).toContain('Open tickets list')
    expect(capabilities).toContain('Open PRs list')
    expect(capabilities).toContain('PR approval/deny actions')
    expect(capabilities).toContain('Stuck items (stalled over limit)')
    expect(capabilities).toContain('MARVIN in-motion work')
    expect(capabilities).toContain('Next in queue')
  })
})
