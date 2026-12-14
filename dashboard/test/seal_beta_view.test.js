import { describe, it, expect } from 'vitest'
import {
  DEFAULT_COLUMNS, ALL_COLUMNS, formatColumnValue, getColumnLabel, deviceRows, buildRows
} from '../src/lib/seal_beta_view.js'

describe('seal_beta_view.js', () => {
  describe('columns', () => {
    it('defines default columns', () => {
      expect(DEFAULT_COLUMNS).toContain('device')
      expect(DEFAULT_COLUMNS).toContain('rating')
      expect(DEFAULT_COLUMNS.length).toBeGreaterThan(0)
    })

    it('defines all available columns', () => {
      expect(ALL_COLUMNS.length).toBeGreaterThan(DEFAULT_COLUMNS.length)
      DEFAULT_COLUMNS.forEach(col => {
        expect(ALL_COLUMNS).toContain(col)
      })
    })
  })

  describe('formatColumnValue', () => {
    it('handles null and undefined as "-"', () => {
      expect(formatColumnValue('rating', null)).toBe('-')
      expect(formatColumnValue('rating', undefined)).toBe('-')
    })

    it('formats lag measurements to 2 decimal places', () => {
      expect(formatColumnValue('lag_p50', 1.23456)).toBe('1.23')
      expect(formatColumnValue('lag_p95', 2.5)).toBe('2.50')
    })

    it('formats rating to 1 decimal place', () => {
      expect(formatColumnValue('rating', 7.456)).toBe('7.5')
    })

    it('formats array fields like model_ids', () => {
      expect(formatColumnValue('model_ids', ['iPhone15,4', 'iPhone16,1'])).toBe('iPhone15,4, iPhone16,1')
    })

    it('formats endings object', () => {
      const endings = { userStop: 5, stuck: 2 }
      const result = formatColumnValue('endings', endings)
      expect(result).toContain('userStop: 5')
      expect(result).toContain('stuck: 2')
    })
  })

  describe('getColumnLabel', () => {
    it('returns label for known columns', () => {
      expect(getColumnLabel('device')).toBe('Device')
      expect(getColumnLabel('lag_p95')).toBe('Lag p95 (s)')
      expect(getColumnLabel('rating')).toBe('Median Rating')
    })

    it('returns column name for unknown columns', () => {
      expect(getColumnLabel('unknown_column')).toBe('unknown_column')
    })
  })

  describe('deviceRows', () => {
    it('transforms by_device into rows', () => {
      const summary = {
        by_device: [
          {
            device: 'iPhone 15',
            model_ids: ['iPhone15,4'],
            conversations: 10,
            median_rating: 7.5,
            lag_p95: 1.5
          }
        ]
      }
      const rows = deviceRows(summary)
      expect(rows).toHaveLength(1)
      expect(rows[0].type).toBe('device')
      expect(rows[0].device).toBe('iPhone 15')
      expect(rows[0].conversations).toBe(10)
    })

    it('returns empty array for missing by_device', () => {
      expect(deviceRows({})).toEqual([])
      expect(deviceRows(null)).toEqual([])
    })
  })

  describe('buildRows', () => {
    it('transforms by_build into rows', () => {
      const summary = {
        by_build: [
          {
            build: '3',
            conversations: 20,
            median_rating: 7.0,
            lag_p95: 1.2
          }
        ]
      }
      const rows = buildRows(summary)
      expect(rows).toHaveLength(1)
      expect(rows[0].type).toBe('build')
      expect(rows[0].build).toBe('3')
      expect(rows[0].conversations).toBe(20)
    })

    it('returns empty array for missing by_build', () => {
      expect(buildRows({})).toEqual([])
      expect(buildRows(null)).toEqual([])
    })
  })
})
