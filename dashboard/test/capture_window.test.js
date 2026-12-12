import { describe, it, expect, vi } from 'vitest'
import { captureWindow, checkPermission } from '../electron/main/capture_window.js'

describe('captureWindow', () => {
  const mockNativeImage = {
    toPNG: vi.fn(() => Buffer.from('PNG_DATA')),
    crop: vi.fn(() => ({
      toPNG: vi.fn(() => Buffer.from('CROPPED_PNG_DATA'))
    }))
  }

  const mockApis = {
    desktopCapturer: {
      getSources: vi.fn(),
      captureScreen: vi.fn()
    },
    screen: {
      getAllDisplays: vi.fn()
    },
    systemPreferences: {
      getMediaAccessStatus: vi.fn()
    },
    nativeImage: mockNativeImage
  }

  it('requires exactly one selector', async () => {
    const result = await captureWindow({
      selector: { screen: true, window: 'Safari' },
      ...mockApis
    })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/exactly one selector/i)
  })

  it('rejects when no selector is provided', async () => {
    const result = await captureWindow({
      selector: {},
      ...mockApis
    })
    expect(result.ok).toBe(false)
  })

  it('denies access when Screen Recording permission is denied', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('denied')
    const result = await captureWindow({
      selector: { screen: true },
      ...mockApis
    })
    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/Screen Recording permission denied/i)
  })

  it('succeeds with --screen selector', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    mockApis.desktopCapturer.getSources.mockResolvedValue([
      { id: 'screen:0', name: 'Built-in Retina Display', displayId: 'display-0' }
    ])
    mockApis.screen.getAllDisplays.mockReturnValue([
      { id: 'display-0', bounds: { width: 1280, height: 800 }, scaleFactor: 2 }
    ])

    const result = await captureWindow({
      selector: { screen: true },
      ...mockApis
    })

    expect(result.ok).toBe(true)
    expect(result.width).toBe(2560)
    expect(result.height).toBe(1600)
    expect(result.pickedLabel).toBe('screen')
  })

  it('succeeds with --rect selector and crops', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    mockApis.desktopCapturer.getSources.mockResolvedValue([
      { id: 'screen:0', name: 'Built-in Retina Display', displayId: 'display-0' }
    ])
    mockApis.screen.getAllDisplays.mockReturnValue([
      { id: 'display-0', bounds: { width: 1280, height: 800 }, scaleFactor: 2 }
    ])

    const result = await captureWindow({
      selector: { rect: { x: 10, y: 20, width: 100, height: 200 } },
      ...mockApis
    })

    expect(result.ok).toBe(true)
    expect(result.width).toBe(200)
    expect(result.height).toBe(400)
  })

  it('finds window by name (case-insensitive substring)', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    mockApis.desktopCapturer.getSources.mockResolvedValue([
      { id: 'window:1', name: 'Safari — Google Search', displayId: 'display-0' }
    ])
    mockApis.screen.getAllDisplays.mockReturnValue([
      { id: 'display-0', bounds: { width: 1280, height: 800 }, scaleFactor: 1 }
    ])

    const result = await captureWindow({
      selector: { window: 'safari' },
      ...mockApis
    })

    expect(result.ok).toBe(true)
    expect(result.pickedLabel).toMatch(/window: Safari/)
  })

  it('rejects window name that does not match', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    mockApis.desktopCapturer.getSources.mockResolvedValue([
      { id: 'window:1', name: 'Safari', displayId: 'display-0' }
    ])

    const result = await captureWindow({
      selector: { window: 'NonExistent' },
      ...mockApis
    })

    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/not found/i)
  })

  it('handles rect with invalid structure', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    const result = await captureWindow({
      selector: { rect: 'invalid' },
      ...mockApis
    })

    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/must be an object/)
  })

  it('handles desktopCapturer.getSources error', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    mockApis.desktopCapturer.getSources.mockRejectedValue(new Error('API error'))

    const result = await captureWindow({
      selector: { screen: true },
      ...mockApis
    })

    expect(result.ok).toBe(false)
    expect(result.reason).toMatch(/Could not query capture sources/)
  })

  it('accounts for display scale factor', async () => {
    mockApis.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
    mockApis.desktopCapturer.getSources.mockResolvedValue([
      { id: 'screen:0', name: 'Display', displayId: 'display-0' }
    ])
    mockApis.screen.getAllDisplays.mockReturnValue([
      { id: 'display-0', bounds: { width: 1920, height: 1200 }, scaleFactor: 1.5 }
    ])

    const result = await captureWindow({
      selector: { screen: true },
      ...mockApis
    })

    expect(result.ok).toBe(true)
    expect(result.width).toBe(2880)
    expect(result.height).toBe(1800)
  })
})

describe('checkPermission', () => {
  it('returns ok:false when permission is denied', () => {
    const result = checkPermission({
      systemPreferences: { getMediaAccessStatus: () => 'denied' }
    })
    expect(result.ok).toBe(false)
    expect(result.permission).toBe('denied')
  })

  it('returns ok:true when permission is granted', () => {
    const result = checkPermission({
      systemPreferences: { getMediaAccessStatus: () => 'granted' }
    })
    expect(result.ok).toBe(true)
    expect(result.permission).toBe('granted')
  })

  it('returns ok:true for undetermined status', () => {
    const result = checkPermission({
      systemPreferences: { getMediaAccessStatus: () => 'unknown' }
    })
    expect(result.ok).toBe(true)
  })
})
