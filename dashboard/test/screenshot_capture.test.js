import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { selectContentPage, captureLaunchEnv, isBlankFrame } from '../src/lib/screenshot_capture.js'

describe('isBlankFrame', () => {
  // Helper to build RGBA data with specified colors
  function rgba(...colors) {
    const buf = Buffer.alloc(colors.length * 4)
    colors.forEach((c, i) => {
      buf[i * 4] = (c >> 16) & 0xff; buf[i * 4 + 1] = (c >> 8) & 0xff; buf[i * 4 + 2] = c & 0xff; buf[i * 4 + 3] = 0xff
    })
    return buf
  }

  it('detects a blank frame (single or very few distinct quantized colors)', () => {
    // All the same color → blank
    expect(isBlankFrame(rgba(0xffffff, 0xffffff, 0xffffff, 0xffffff))).toBe(true)
  })

  it('detects when quantized colors are below threshold', () => {
    // Two very similar colors quantize to one → blank
    expect(isBlankFrame(rgba(0xffffff, 0xfefefe, 0xfefefe, 0xfefefe))).toBe(true)
  })

  it('rejects a frame with enough distinct quantized colors', () => {
    // Four distinct colors → not blank
    expect(isBlankFrame(rgba(0xff0000, 0x00ff00, 0x0000ff, 0xffff00))).toBe(false)
  })

  it('handles a black (empty) frame as blank', () => {
    expect(isBlankFrame(rgba(0x000000, 0x000000, 0x000000, 0x000000))).toBe(true)
  })

  it('fails closed on empty buffer', () => {
    expect(isBlankFrame(Buffer.alloc(0))).toBe(true)
  })

  it('fails closed on malformed input (not enough bytes)', () => {
    expect(isBlankFrame(Buffer.alloc(3))).toBe(true)
  })

  it('fails closed on null', () => {
    expect(isBlankFrame(null)).toBe(true)
  })

  it('fails closed on undefined', () => {
    expect(isBlankFrame(undefined)).toBe(true)
  })
})

describe('captureLaunchEnv', () => {
  it('gives the capture copy an ephemeral refresh port and marks it as evidence capture', () => {
    const env = captureLaunchEnv({ PATH: '/usr/bin', HOME: '/Users/x' })
    expect(env.MARVIN_DASHBOARD_REFRESH_PORT).toBe('0')
    expect(env.MARVIN_EVIDENCE_CAPTURE).toBe('1')
    expect(env.PATH).toBe('/usr/bin')
    expect(env.HOME).toBe('/Users/x')
  })

  it('overrides an inherited refresh port so the copy can never take the real one', () => {
    const env = captureLaunchEnv({ MARVIN_DASHBOARD_REFRESH_PORT: '7879', MARVIN_EVIDENCE_CAPTURE: '0' })
    expect(env.MARVIN_DASHBOARD_REFRESH_PORT).toBe('0')
    expect(env.MARVIN_EVIDENCE_CAPTURE).toBe('1')
  })

  it('does not mutate the env it was given', () => {
    const base = { MARVIN_DASHBOARD_REFRESH_PORT: '7879' }
    captureLaunchEnv(base)
    expect(base).toEqual({ MARVIN_DASHBOARD_REFRESH_PORT: '7879' })
  })

  it('drops undefined values (child_process env must be strings)', () => {
    const env = captureLaunchEnv({ A: 'a', B: undefined })
    expect('B' in env).toBe(false)
  })

  it('is what capture_screenshot.mjs actually passes to the launched app', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../scripts/capture_screenshot.mjs'), 'utf8')
    expect(src).toMatch(/import \{[^}]*captureLaunchEnv[^}]*\} from '\.\.\/src\/lib\/screenshot_capture\.js'/)
    // Since #421 the app is launched by captureViaCdp (Playwright's chromium.launch rejected Electron's app dir).
    expect(src).toMatch(/captureViaCdp\(\{[\s\S]*env:\s*captureLaunchEnv\(process\.env\)[\s\S]*\}\)/)
    expect(src).not.toMatch(/chromium\.launch\(/)
  })
})

describe('capture_screenshot.mjs CLI', () => {
  it('accepts an optional hover selector as a third argument', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../scripts/capture_screenshot.mjs'), 'utf8')
    expect(src).toMatch(/const hoverSelector = process\.argv\[3\]/)
    expect(src).toMatch(/hoverSelector/)
  })

  it('forwards the hover selector to captureViaCdp', () => {
    const src = readFileSync(path.resolve(import.meta.dirname, '../scripts/capture_screenshot.mjs'), 'utf8')
    expect(src).toMatch(/captureViaCdp\(\{[\s\S]*hoverSelector[\s\S]*\}\)/)
  })
})

describe('selectContentPage', () => {
  it('returns the first non-devtools page', () => {
    const pages = [
      { url: () => 'devtools://whatever' },
      { url: () => 'http://localhost:5173/' },
      { url: () => 'http://localhost:5173/other' },
    ]
    expect(selectContentPage(pages)).toBe(pages[1])
  })

  it('skips devtools:// pages', () => {
    const pages = [
      { url: () => 'devtools://one' },
      { url: () => 'devtools://two' },
      { url: () => 'about:blank' },
    ]
    expect(selectContentPage(pages)).toBe(pages[2])
  })

  it('returns null when there are no pages', () => {
    expect(selectContentPage([])).toBe(null)
  })

  it('returns null when all pages are devtools', () => {
    const pages = [
      { url: () => 'devtools://one' },
      { url: () => 'devtools://two' },
    ]
    expect(selectContentPage(pages)).toBe(null)
  })

  it('handles pages with missing or falsy url methods', () => {
    const pages = [
      { url: () => '' },
      { url: () => 'http://localhost:5173/' },
    ]
    expect(selectContentPage(pages)).toBe(pages[1])
  })
})
