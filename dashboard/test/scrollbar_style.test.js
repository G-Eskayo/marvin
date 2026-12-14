// Dashboard scrollbars (Gil, 2026-12-02, option D "hidden until hover", boxy like the terminal): no bar at rest, a
// square amber bar while the pointer is over a scrollable area, full amber while dragged. Colours come from the
// MARVIN palette (config/palette/wezterm.json) and must clear WCAG's 3:1 for UI parts on the dashboard background.
import { readFileSync } from 'fs'
import { describe, it, expect } from 'vitest'

const css = readFileSync(new URL('../src/index.css', import.meta.url), 'utf8')
const rule = (selector) => {
  const at = css.indexOf(selector + ' {')
  if (at < 0) return null
  return css.slice(at, css.indexOf('}', at))
}
const lum = (hex) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4))
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}
const ratio = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05) }
const BG = ['#0f1117', '#0a0a0a']   // the window background and the panels

describe('scrollbars', () => {
  it('show nothing at rest', () => {
    expect(rule('::-webkit-scrollbar-thumb')).toMatch(/background:\s*transparent/)
    expect(rule('::-webkit-scrollbar-track')).toMatch(/background:\s*transparent/)
  })
  it('are square, like the terminal', () => {
    expect(rule('::-webkit-scrollbar-thumb')).toMatch(/border-radius:\s*0/)
  })
  it('appear in amber over a scrollable area and brighten while dragged, readable on every background', () => {
    const hover = rule('*:hover::-webkit-scrollbar-thumb').match(/background:\s*(#[0-9a-fA-F]{6})/)[1]
    const drag = rule('::-webkit-scrollbar-thumb:active').match(/background:\s*(#[0-9a-fA-F]{6})/)[1]
    for (const bg of BG) {
      expect(ratio(hover, bg)).toBeGreaterThanOrEqual(3)
      expect(ratio(drag, bg)).toBeGreaterThanOrEqual(3)
    }
    expect(drag.toLowerCase()).toBe('#f0b32a')
  })
  it('have exactly one scrollbar block (no duplicates)', () => {
    // Extract full CSS selectors that contain ::-webkit-scrollbar
    const fullSelectors = css.match(/[^{}]*::-webkit-scrollbar[^{]*(?={)/g) || []
    expect(fullSelectors.length).toBeGreaterThan(0)
    // Verify each unique full selector appears exactly once (no duplicates)
    const uniqueSelectors = new Set()
    fullSelectors.forEach(selector => {
      const trimmed = selector.trim()
      // Use word boundary or non-word character lookbehind to avoid matching as substring
      const escaped = trimmed.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      const pattern = `(?:^|\\s)${escaped}\\s*{`
      const occurrences = (css.match(new RegExp(pattern, 'gm')) || []).length
      expect(occurrences).toBe(1)
      uniqueSelectors.add(trimmed)
    })
    // Verify no duplicates were found during the matching
    expect(fullSelectors.length).toBe(uniqueSelectors.size)
  })
  it('keep track and corner transparent at rest', () => {
    expect(rule('::-webkit-scrollbar-track')).toMatch(/background:\s*transparent/)
    expect(rule('::-webkit-scrollbar-corner')).toMatch(/background:\s*transparent/)
  })
  it('never style track or corner under :hover or :active', () => {
    const hoverSelectors = (css.match(/:hover::-webkit-scrollbar-(?:track|corner)/g) || []).length
    const activeSelectors = (css.match(/:active::-webkit-scrollbar-(?:track|corner)/g) || []).length
    expect(hoverSelectors).toBe(0)
    expect(activeSelectors).toBe(0)
  })
})
