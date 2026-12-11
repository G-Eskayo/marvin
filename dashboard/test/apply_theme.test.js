import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { buildThemeProperties, applyTheme } from '../src/lib/apply_theme.js'

describe('apply_theme', () => {
  describe('buildThemeProperties', () => {
    it('converts colours object to CSS custom properties', () => {
      const colours = {
        background: '#000',
        accent: '#f0b32a',
        ok: '#54ff8a',
        error: '#ff645a',
        orange: '#ff6a1f',
        moon: '#cfd6e6',
        'dim-label': '#b89235',
        number: '#b89235'
      }
      const props = buildThemeProperties(colours)
      expect(props['--dash']).toBe('#000')
      expect(props['--bg']).toBe('#000')
      expect(props['--amber']).toBe('#f0b32a')
      expect(props['--green']).toBe('#54ff8a')
      expect(props['--red']).toBe('#ff645a')
      expect(props['--orange']).toBe('#ff6a1f')
      expect(props['--moon']).toBe('#cfd6e6')
      expect(props['--dim']).toBe('#b89235')
    })

    it('provides defaults when colours object is missing keys', () => {
      const colours = {}
      const props = buildThemeProperties(colours)
      expect(props['--dash']).toBe('#000')
      expect(props['--bg']).toBe('#000')
      expect(props['--amber']).toBe('#f0b32a')
      expect(props['--green']).toBe('#54ff8a')
      expect(props['--red']).toBe('#ff645a')
    })

    it('handles undefined or null colours safely', () => {
      expect(buildThemeProperties(undefined)).toEqual({})
      expect(buildThemeProperties(null)).toEqual({})
      expect(buildThemeProperties('not an object')).toEqual({})
    })

    it('is repeat-safe (calling twice produces the same result)', () => {
      const colours = { background: '#000', accent: '#f0b32a' }
      const result1 = buildThemeProperties(colours)
      const result2 = buildThemeProperties(colours)
      expect(result1).toEqual(result2)
    })
  })

  describe('applyTheme', () => {
    let testElement
    let savedDocument

    beforeEach(() => {
      // Mock style object with Map-based storage
      const createStyleMock = () => {
        const storage = new Map()
        return {
          setProperty: (key, value) => { storage.set(key, value) },
          getPropertyValue: (key) => storage.get(key) || '',
          removeProperty: (key) => { storage.delete(key) }
        }
      }

      // Mock element with style
      testElement = {
        style: createStyleMock()
      }

      // Mock document object
      savedDocument = global.document
      global.document = {
        documentElement: {
          style: createStyleMock()
        },
        createElement: vi.fn(() => testElement),
        body: { appendChild: vi.fn() }
      }
    })

    afterEach(() => {
      global.document = savedDocument
    })

    it('sets CSS custom properties on a DOM element', () => {
      const colours = { background: '#000', accent: '#f0b32a' }
      applyTheme(colours, testElement)
      expect(testElement.style.getPropertyValue('--dash')).toBe('#000')
      expect(testElement.style.getPropertyValue('--bg')).toBe('#000')
      expect(testElement.style.getPropertyValue('--amber')).toBe('#f0b32a')
    })

    it('defaults to document.documentElement when no element is provided', () => {
      const colours = { background: '#000' }
      applyTheme(colours)
      expect(global.document.documentElement.style.getPropertyValue('--dash')).toBe('#000')
      expect(global.document.documentElement.style.getPropertyValue('--bg')).toBe('#000')
      global.document.documentElement.style.removeProperty('--dash')
      global.document.documentElement.style.removeProperty('--bg')
    })

    it('handles missing element gracefully', () => {
      const colours = { background: '#000' }
      expect(() => applyTheme(colours, null)).not.toThrow()
      expect(() => applyTheme(colours, undefined)).not.toThrow()
    })

    it('is repeat-safe (calling twice on the same element)', () => {
      const colours = { background: '#000', accent: '#f0b32a' }
      applyTheme(colours, testElement)
      const firstValue = testElement.style.getPropertyValue('--dash')
      applyTheme(colours, testElement)
      const secondValue = testElement.style.getPropertyValue('--dash')
      expect(firstValue).toBe('#000')
      expect(secondValue).toBe('#000')
      expect(firstValue).toBe(secondValue)
    })

    it('handles empty colours object', () => {
      expect(() => applyTheme({}, testElement)).not.toThrow()
    })
  })
})
