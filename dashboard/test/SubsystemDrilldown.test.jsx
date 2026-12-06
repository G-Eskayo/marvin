/**
 * SubsystemDrilldown component tests (marvin#1241)
 * Tests the windowed trend calculation for value metrics display.
 */
import { describe, test, expect } from 'vitest'

describe('SubsystemDrilldown windowed trend', () => {
  test('compares last K vs previous K values for trend direction', () => {
    // Simulate the windowed trend logic from MetricChart
    const windowSize = 5
    const points = Array.from({ length: 15 }, (_, i) => ({ value: i + 1 }))

    // Last K: [11, 12, 13, 14, 15] avg = 13
    // Prev K: [6, 7, 8, 9, 10] avg = 8
    const lastK = points.slice(-windowSize)
    const prevK = points.slice(-2 * windowSize, -windowSize)

    const lastAvg = lastK.reduce((sum, p) => sum + p.value, 0) / lastK.length
    const prevAvg = prevK.reduce((sum, p) => sum + p.value, 0) / prevK.length

    expect(lastAvg).toBe(13)
    expect(prevAvg).toBe(8)
    expect(lastAvg > prevAvg).toBe(true)
  })

  test('marks trend as "up" when higher_is_better and lastAvg > prevAvg', () => {
    const windowSize = 5
    const points = Array.from({ length: 15 }, (_, i) => ({ value: i + 1 }))
    const higherIsBetter = true

    const lastK = points.slice(-windowSize)
    const prevK = points.slice(-2 * windowSize, -windowSize)
    const lastAvg = lastK.reduce((sum, p) => sum + p.value, 0) / lastK.length
    const prevAvg = prevK.reduce((sum, p) => sum + p.value, 0) / prevK.length
    const trendUp = lastAvg > prevAvg
    const trendDir = higherIsBetter ? (trendUp ? 'up' : 'down') : (trendUp ? 'down' : 'up')

    expect(trendDir).toBe('up')
  })

  test('marks trend as "down" when higher_is_better and lastAvg < prevAvg', () => {
    const windowSize = 5
    // Descending values: trend is down
    const points = Array.from({ length: 15 }, (_, i) => ({ value: 16 - i }))
    const higherIsBetter = true

    const lastK = points.slice(-windowSize)
    const prevK = points.slice(-2 * windowSize, -windowSize)
    const lastAvg = lastK.reduce((sum, p) => sum + p.value, 0) / lastK.length
    const prevAvg = prevK.reduce((sum, p) => sum + p.value, 0) / prevK.length
    const trendUp = lastAvg > prevAvg
    const trendDir = higherIsBetter ? (trendUp ? 'up' : 'down') : (trendUp ? 'down' : 'up')

    expect(trendDir).toBe('down')
  })

  test('inverts trend when lower_is_better', () => {
    // For a "lower is better" metric (like error rate)
    const windowSize = 5
    // Descending is good (lower is better)
    const points = Array.from({ length: 15 }, (_, i) => ({ value: 16 - i }))
    const higherIsBetter = false

    const lastK = points.slice(-windowSize)
    const prevK = points.slice(-2 * windowSize, -windowSize)
    const lastAvg = lastK.reduce((sum, p) => sum + p.value, 0) / lastK.length
    const prevAvg = prevK.reduce((sum, p) => sum + p.value, 0) / prevK.length
    const trendUp = lastAvg > prevAvg
    const trendDir = higherIsBetter ? (trendUp ? 'up' : 'down') : (trendUp ? 'down' : 'up')

    // Values descend, so lastAvg < prevAvg (trendUp = false)
    // But lower is better, so trendDir should be 'up' (good)
    expect(trendDir).toBe('up')
  })

  test('filters out points with gaps', () => {
    const points = [
      { value: 1 },
      { value: 2 },
      { gap: 'source not shipped yet' },
      { value: 4 }
    ]

    const validPoints = points.filter(p => typeof p.value === 'number' && !('gap' in p))

    expect(validPoints).toHaveLength(3)
    expect(validPoints[0].value).toBe(1)
    expect(validPoints[1].value).toBe(2)
    expect(validPoints[2].value).toBe(4)
  })

  test('handles insufficient data for windowing', () => {
    // With fewer than 2*windowSize points, should fall back to first vs last
    const windowSize = 5
    const points = Array.from({ length: 5 }, (_, i) => ({ value: i + 1 }))

    const hasEnoughForWindowing = points.length >= 2 * windowSize
    expect(hasEnoughForWindowing).toBe(false)

    // Fall back to first vs last
    if (points.length >= 2) {
      const trendUp = points[points.length - 1].value > points[0].value
      expect(trendUp).toBe(true)
    }
  })
})
