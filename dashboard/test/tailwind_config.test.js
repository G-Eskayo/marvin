import { describe, it, expect } from 'vitest'
import { fileURLToPath } from 'url'
import { dirname, resolve } from 'path'
import { readFileSync } from 'fs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const REPO = resolve(__dirname, '..')
const PALETTE_FILE = resolve(REPO, '../config/palette/marvin.json')
const CONFIG_FILE = resolve(REPO, 'tailwind.config.js')

describe('Tailwind config palette loading', () => {
  it('marvin.json palette file exists and is readable', () => {
    const content = readFileSync(PALETTE_FILE, 'utf8')
    expect(content).toBeTruthy()
  })

  it('tailwind.config.js file exists', () => {
    const content = readFileSync(CONFIG_FILE, 'utf8')
    expect(content).toBeTruthy()
  })

  it('palette has required sections for Tailwind integration', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    expect(palette.colours).toBeDefined()
    expect(palette.type).toBeDefined()
    expect(palette.radius).toBeDefined()
  })

  it('colours section has all required semantic tokens', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    const required = ['background', 'accent', 'ok', 'error', 'orange', 'moon', 'dim-label', 'number']
    required.forEach(key => {
      expect(palette.colours[key]).toBeDefined()
      expect(typeof palette.colours[key]).toBe('string')
    })
  })

  it('type section has mono and display fonts', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    expect(palette.type.mono).toBe('Share Tech Mono')
    expect(palette.type.display).toBe('Saira Condensed')
  })

  it('radius section has square corners for sm through 3xl', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    const roundedKeys = ['sm', 'md', 'lg', 'xl', '2xl', '3xl', 'none']
    roundedKeys.forEach(key => {
      expect(palette.radius[key]).toBe('0px')
    })
  })

  it('radius.full is not forced to 0px (preserved for Tailwind)', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    // full should be unset (not in the palette) so Tailwind's default 9999px is used
    expect(palette.radius.full).toBeUndefined()
  })

  it('palette contains no forbidden deprecated colors', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    const palette_str = JSON.stringify(palette)
    // These are the old AAA-unsafe colors that should NOT appear anywhere
    expect(palette_str).not.toContain('#8d7a4e') // old dim-label
    expect(palette_str).not.toContain('#9c8758') // old number-colour
  })

  it('all pairs target #000 background, not old backgrounds', () => {
    const palette = JSON.parse(readFileSync(PALETTE_FILE, 'utf8'))
    palette.pairs?.forEach(pair => {
      if ('bg' in pair) {
        expect(pair.bg).not.toBe('#0f1117')
        expect(pair.bg).not.toBe('#05040A')
      }
    })
  })

  it('tailwind config file contains generated-from comment', () => {
    const content = readFileSync(CONFIG_FILE, 'utf8')
    expect(content).toContain('config/palette/marvin.json')
  })

  it('tailwind config extends theme colors, radius, and fonts', () => {
    const content = readFileSync(CONFIG_FILE, 'utf8')
    expect(content).toContain('colors: tailwindColors')
    expect(content).toContain('borderRadius: tailwindRadius')
    expect(content).toContain('fontFamily: tailwindFonts')
  })
})
