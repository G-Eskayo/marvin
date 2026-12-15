import { describe, it, expect, vi } from 'vitest'
import { getThemeBackground, getThemePalette, paletteFilePath } from '../electron/main/theme.js'
import { buildThemeProperties } from '../src/lib/apply_theme.js'

describe('Theme helpers (test group 1 & 3: DI-based theme functions)', () => {
  describe('getThemeBackground with injectable params', () => {
    it('calls read with the provided file path', () => {
      const mockRead = vi.fn(() => '{"colours": {"background": "#123456"}}')
      const mockFile = '/custom/path/palette.json'
      const result = getThemeBackground(mockFile, mockRead)
      expect(mockRead).toHaveBeenCalledWith(mockFile, 'utf8')
      expect(result).toBe('#123456')
    })

    it('falls back to #000 when file is missing', () => {
      const mockRead = vi.fn(() => { throw new Error('ENOENT') })
      const result = getThemeBackground('/missing/file.json', mockRead)
      expect(result).toBe('#000')
    })

    it('falls back to #000 when JSON is malformed', () => {
      const mockRead = vi.fn(() => 'not valid json')
      const result = getThemeBackground('/bad/file.json', mockRead)
      expect(result).toBe('#000')
    })

    it('falls back to #000 when colours.background is missing', () => {
      const mockRead = vi.fn(() => '{"colours": {"accent": "#fff"}}')
      const result = getThemeBackground('/incomplete/palette.json', mockRead)
      expect(result).toBe('#000')
    })

    it('returns real value with valid palette', () => {
      const mockRead = vi.fn(() => '{"colours": {"background": "#0f1117"}}')
      const result = getThemeBackground('/valid/palette.json', mockRead)
      expect(result).toBe('#0f1117')
    })

    it('still works with no args (dev default path)', () => {
      // This test verifies backward compatibility
      const result = getThemeBackground()
      expect(typeof result).toBe('string')
      expect(result).toMatch(/^#/)
    })
  })

  describe('getThemePalette with injectable params', () => {
    it('returns full palette when valid', () => {
      const palette = { colours: { background: '#000', accent: '#f0b32a' } }
      const mockRead = vi.fn(() => JSON.stringify(palette))
      const result = getThemePalette('/valid/palette.json', mockRead)
      expect(result).toEqual(palette)
    })

    it('falls back to default when file missing', () => {
      const mockRead = vi.fn(() => { throw new Error('ENOENT') })
      const result = getThemePalette('/missing/palette.json', mockRead)
      expect(result.colours?.background).toBe('#000')
    })

    it('falls back to default when JSON invalid', () => {
      const mockRead = vi.fn(() => 'not json')
      const result = getThemePalette('/bad/palette.json', mockRead)
      expect(result.colours?.background).toBe('#000')
    })
  })

  describe('paletteFilePath path resolution', () => {
    it('resolves to resources/config in packaged build', () => {
      const getAppPath = vi.fn(() => '/app/resources')
      const result = paletteFilePath({ isPackaged: true, getAppPath }, '/app/resources')
      expect(result).toBe('/app/resources/config/palette/marvin.json')
    })

    it('resolves relative to app in dev', () => {
      const getAppPath = vi.fn(() => '/app')
      const result = paletteFilePath({ isPackaged: false, getAppPath }, '/ignored')
      expect(result).toContain('config/palette/marvin.json')
    })
  })

  describe('CSS variable mapping (test group 1 & 9: mapping check)', () => {
    it('maps all palette colours to CSS properties', () => {
      const palette = {
        colours: {
          background: '#000',
          accent: '#f0b32a',
          ok: '#54ff8a',
          error: '#ff645a',
          orange: '#ff6a1f',
          moon: '#cfd6e6',
          'dim-label': '#b89235',
        }
      }
      const props = buildThemeProperties(palette.colours)
      expect(props['--dash']).toBe('#000')
      expect(props['--bg']).toBe('#000')
      expect(props['--amber']).toBe('#f0b32a')
      expect(props['--green']).toBe('#54ff8a')
      expect(props['--red']).toBe('#ff645a')
      expect(props['--orange']).toBe('#ff6a1f')
      expect(props['--moon']).toBe('#cfd6e6')
      expect(props['--dim']).toBe('#b89235')
    })

    it('provides fallbacks for missing palette keys', () => {
      const palette = { colours: {} }
      const props = buildThemeProperties(palette.colours)
      expect(props['--dash']).toBe('#000')
      expect(props['--bg']).toBe('#000')
      expect(props['--amber']).toBe('#f0b32a')
      expect(props['--green']).toBe('#54ff8a')
    })
  })
})
