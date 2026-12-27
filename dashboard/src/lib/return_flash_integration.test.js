import { describe, it, expect, beforeEach, vi } from 'vitest'
import { nextReturnFlash, takePendingFlash, resetFlashState } from './return_flash.js'

// Integration test: simulates the HealthDashboard drill-down scenario
// User clicks a check, drills down, presses back, and the flash should fire
describe('return flash integration: drill-down and return', () => {
  beforeEach(() => {
    resetFlashState()
  })

  it('applies flash when returning from drill-down (pending key survives unmount)', () => {
    // Create a mock container ref that simulates React ref behavior
    const containerRef = { current: null }

    // User clicks a check to drill down
    // 1. Set the pending flash
    nextReturnFlash('check:1')

    // 2. Drill-down: container ref is null (grid unmounted while drill-down shows)
    // useReturnFlash effect tries to consume the key but fails because container is not ready
    expect(takePendingFlash(containerRef)).toBeNull('pending key not consumed when container not ready')

    // 3. User returns from drill-down: grid is mounted again (same ref now points to new grid)
    containerRef.current = { querySelector: () => null }

    // Key should be consumable now that container is ready
    expect(takePendingFlash(containerRef)).toBe('check:1', 'key should be consumable when container is ready')
  })

  it('handles rapid drill-down cycles with the same key', () => {
    const containerRef = { current: { querySelector: () => null } }

    // First drill-down cycle
    nextReturnFlash('check:1')
    expect(takePendingFlash(containerRef)).toBe('check:1', 'first cycle consumes key')

    // User immediately opens same check again (without calling resetFlashState, as production doesn't)
    nextReturnFlash('check:1')

    // Second cycle with same key should work because nextReturnFlash cleared consumed
    expect(takePendingFlash(containerRef)).toBe('check:1', 'second cycle should consume same key (consumed was cleared)')

    // A third cycle to verify it still works
    nextReturnFlash('check:1')
    expect(takePendingFlash(containerRef)).toBe('check:1', 'third cycle should also consume same key')
  })
})
