// Screen capture logic tests: request parsing, source selection, rect validation.
import { describe, it, expect } from 'vitest'
import { parseCaptureRequest, pickSource, validateRect } from '../electron/main/capture.js'

describe('parseCaptureRequest', () => {
  it('parses valid capture requests with all fields', () => {
    const req = {
      title: 'Screenshot',
      app: 'com.apple.finder',
      rect: { x: 0, y: 0, width: 800, height: 600 },
      screen: 0,
      out: '/tmp/out.png'
    }
    const result = parseCaptureRequest(req, ['/tmp'])
    expect(result.ok).toBe(true)
    expect(result.req).toEqual(req)
  })

  it('parses minimal requests with only required out field', () => {
    const result = parseCaptureRequest({ out: '/Users/t/shot.png' }, ['/Users/t'])
    expect(result.ok).toBe(true)
    expect(result.req.out).toBe('/Users/t/shot.png')
    expect(result.req.title).toBeUndefined()
  })

  it('allows rect with only width/height (no x/y)', () => {
    const result = parseCaptureRequest({ rect: { width: 640, height: 480 }, out: '/tmp/out.png' })
    expect(result.ok).toBe(true)
    expect(result.req.rect).toEqual({ width: 640, height: 480 })
  })

  it('refuses missing out path', () => {
    const result = parseCaptureRequest({ title: 'Screenshot' })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/path/)
  })

  it('refuses non-absolute out path', () => {
    const result = parseCaptureRequest({ out: 'relative/path.png' })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/absolute/)
  })

  it('refuses invalid rect dimensions', () => {
    const result = parseCaptureRequest({ rect: { x: 0, y: 0, width: -1, height: 600 }, out: '/tmp/out.png' })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/bounds|dimension/)
  })

  it('refuses non-integer screen number', () => {
    const result = parseCaptureRequest({ screen: 'primary', out: '/tmp/out.png' })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/screen/)
  })

  it('refuses null/undefined out', () => {
    expect(parseCaptureRequest({ out: null }).ok).toBe(false)
    expect(parseCaptureRequest({ out: undefined }).ok).toBe(false)
    expect(parseCaptureRequest({}).ok).toBe(false)
  })

  it('allows title and app to be strings, trims them', () => {
    const result = parseCaptureRequest({ title: '  Screenshot  ', app: ' Finder ', out: '/tmp/out.png' }, ['/tmp'])
    expect(result.ok).toBe(true)
    expect(result.req.title).toBe('Screenshot')
    expect(result.req.app).toBe('Finder')
  })

  it('handles permission check request (check: true)', () => {
    const result = parseCaptureRequest({ check: true }, ['/tmp'])
    expect(result.ok).toBe(true)
    expect(result.req.check).toBe(true)
  })

  it('rejects output path without .png extension', () => {
    const result = parseCaptureRequest({ out: '/tmp/out.jpg' }, ['/tmp'])
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/\.png/)
  })

  it('rejects output path not in allowed roots', () => {
    const result = parseCaptureRequest({ out: '/etc/passwd.png' }, ['/tmp', process.env.HOME || '/Users/test'])
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/allowed|directory/)
  })

  it('allows output in home directory when it is in allowed roots', () => {
    const home = process.env.HOME || '/Users/test'
    const result = parseCaptureRequest({ out: `${home}/Desktop/screenshot.png` }, [home])
    expect(result.ok).toBe(true)
  })

  it('allows output in /tmp when it is in allowed roots', () => {
    const result = parseCaptureRequest({ out: '/tmp/capture.png' }, ['/tmp'])
    expect(result.ok).toBe(true)
  })
})

describe('pickSource', () => {
  it('picks the first window of the named app when app is requested', () => {
    const sources = [
      { id: 'screen:0', name: 'Built-in Retina Display', type: 'screen' },
      { id: 'window:1', name: 'Finder', appIcon: null, type: 'window' },
      { id: 'window:2', name: 'Script Editor', appIcon: null, type: 'window' },
      { id: 'window:3', name: 'Finder Window', appIcon: null, type: 'window' }
    ]
    const result = pickSource(sources, { app: 'Finder' })
    expect(result).toMatchObject({
      ok: true,
      source: sources[1],
      picked: expect.stringMatching(/picked.*Finder.*window 1 of 4/)
    })
  })

  it('picks screen by index when screen is requested', () => {
    const sources = [
      { id: 'screen:0', name: 'Built-in Retina Display', type: 'screen' },
      { id: 'screen:1', name: 'External Display', type: 'screen' }
    ]
    const result = pickSource(sources, { screen: 0 })
    expect(result).toMatchObject({
      ok: true,
      source: sources[0],
      picked: 'picked screen 0 (screen 0 of 2)'
    })
  })

  it('picks first screen when no screen specified', () => {
    const sources = [
      { id: 'screen:0', name: 'Built-in Display', type: 'screen' },
      { id: 'screen:1', name: 'External', type: 'screen' }
    ]
    const result = pickSource(sources, {})
    expect(result.ok).toBe(true)
    expect(result.source.id).toBe('screen:0')
  })

  it('picks first window matching title when title is specified', () => {
    const sources = [
      { id: 'screen:0', name: 'Built-in Display', type: 'screen' },
      { id: 'window:1', name: 'Terminal', type: 'window' },
      { id: 'window:2', name: 'Terminal', type: 'window' },
      { id: 'window:3', name: 'Code', type: 'window' }
    ]
    const result = pickSource(sources, { title: 'Terminal' })
    expect(result).toMatchObject({
      ok: true,
      source: sources[1],
      picked: 'picked window "Terminal" (window 1 of 4)'
    })
  })

  it('refuses when app is not found', () => {
    const sources = [
      { id: 'screen:0', name: 'Display', type: 'screen' },
      { id: 'window:1', name: 'Finder', type: 'window' }
    ]
    const result = pickSource(sources, { app: 'NonExistent' })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/not found|no.*window/)
  })

  it('refuses when screen index is out of range', () => {
    const sources = [{ id: 'screen:0', name: 'Display', type: 'screen' }]
    const result = pickSource(sources, { screen: 5 })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/screen.*not found|index/)
  })

  it('refuses when title is not found', () => {
    const sources = [
      { id: 'screen:0', name: 'Display', type: 'screen' },
      { id: 'window:1', name: 'Finder', type: 'window' }
    ]
    const result = pickSource(sources, { title: 'Missing' })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/not found|no.*window/)
  })

  it('includes source count in the picked note', () => {
    const sources = [
      { id: 'screen:0', name: 'Display', type: 'screen' },
      { id: 'window:1', name: 'App1', type: 'window' },
      { id: 'window:2', name: 'App2', type: 'window' },
      { id: 'window:3', name: 'App3', type: 'window' }
    ]
    const result = pickSource(sources, { title: 'App2' })
    expect(result.picked).toMatch(/4/)
  })
})

describe('validateRect', () => {
  it('allows full-screen capture with no rect', () => {
    const result = validateRect(undefined, { width: 1920, height: 1080 })
    expect(result).toEqual({ x: 0, y: 0, width: 1920, height: 1080 })
  })

  it('validates and returns a valid rect', () => {
    const rect = { x: 100, y: 200, width: 640, height: 480 }
    const result = validateRect(rect, { width: 1920, height: 1080 })
    expect(result).toEqual(rect)
  })

  it('allows partial specification (uses source dimensions for omitted fields)', () => {
    const rect = { width: 640, height: 480 }
    const result = validateRect(rect, { width: 1920, height: 1080 })
    expect(result.x).toBe(0)
    expect(result.y).toBe(0)
    expect(result.width).toBe(640)
    expect(result.height).toBe(480)
  })

  it('refuses negative coordinates', () => {
    const rect = { x: -100, y: 0, width: 640, height: 480 }
    const result = validateRect(rect, { width: 1920, height: 1080 })
    expect(result).toMatchObject({ error: true })
    expect(result.reason).toMatch(/negative|coordinate/)
  })

  it('refuses dimensions exceeding source bounds', () => {
    const rect = { x: 100, y: 100, width: 2000, height: 1080 }
    const result = validateRect(rect, { width: 1920, height: 1080 })
    expect(result).toMatchObject({ error: true })
    expect(result.reason).toMatch(/exceed|bounds/)
  })

  it('refuses zero or negative dimensions', () => {
    const rect = { x: 0, y: 0, width: 0, height: 480 }
    const result = validateRect(rect, { width: 1920, height: 1080 })
    expect(result).toMatchObject({ error: true })
    expect(result.reason).toMatch(/positive|dimension/)
  })
})
