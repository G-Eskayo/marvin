// Capture window tests: permission checks, source retrieval, encoding flow.
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createCapture } from '../electron/main/capture_window.js'

describe('createCapture', () => {
  let capture
  let mocks

  beforeEach(() => {
    mocks = {
      desktopCapturer: {
        getSources: vi.fn()
      },
      systemPreferences: {
        getMediaAccessStatus: vi.fn(),
        askForMediaAccess: vi.fn()
      },
      screen: {
        getAllDisplays: vi.fn().mockReturnValue([
          { id: 'screen:0', bounds: { x: 0, y: 0, width: 1920, height: 1080 } }
        ])
      },
      writeFile: vi.fn((path, buffer, callback) => {
        callback(null)
      })
    }
    capture = createCapture(mocks)
  })

  describe('checkPermission', () => {
    it('checks screen capture permission, not microphone', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(true)
      expect(mocks.systemPreferences.getMediaAccessStatus).toHaveBeenCalledWith('screen')
      expect(mocks.systemPreferences.getMediaAccessStatus).not.toHaveBeenCalledWith('microphone')
    })

    it('returns ok when screen permission is granted', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(true)
    })

    it('requests screen permission when status is unknown', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('unknown')
      mocks.systemPreferences.askForMediaAccess.mockResolvedValue(true)
      const result = await capture.checkPermission()
      expect(result.ok).toBe(true)
      expect(mocks.systemPreferences.askForMediaAccess).toHaveBeenCalledWith('screen')
    })

    it('returns error when permission is denied and does not ask again', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('denied')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/permission|denied/)
      expect(mocks.systemPreferences.askForMediaAccess).not.toHaveBeenCalled()
    })

    it('assumes granted when permission check is not available', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue(undefined)
      const result = await capture.checkPermission()
      expect(result.ok).toBe(true)
    })
  })

  describe('handle', () => {
    it('captures screen and writes valid PNG to file', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      // Provide a real PNG header + minimal data
      const validPng = Buffer.from([
        0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, // PNG signature
        0x00, 0x00, 0x00, 0x0d, // IHDR chunk size
        0x49, 0x48, 0x44, 0x52, // IHDR
        0x00, 0x00, 0x00, 0x01, // width: 1
        0x00, 0x00, 0x00, 0x01, // height: 1
        0x08, 0x02, 0x00, 0x00, 0x00 // bit depth, color type, etc.
      ])

      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          displayId: 'screen:0',
          name: 'Built-in Display',
          type: 'screen',
          thumbnail: { toPNG: () => validPng }
        }
      ])

      let capturedData
      mocks.writeFile.mockImplementation((path, buffer, callback) => {
        capturedData = buffer
        callback(null)
      })

      const result = await capture.handle({
        out: '/tmp/capture.png',
        screen: 0
      })

      expect(result.ok).toBe(true)
      expect(capturedData).toBeDefined()
      // Validate PNG signature
      expect(capturedData[0]).toBe(0x89)
      expect(capturedData[1]).toBe(0x50)
      expect(capturedData[2]).toBe(0x4e)
      expect(capturedData[3]).toBe(0x47)
      expect(capturedData.length).toBeGreaterThan(8)
    })

    it('returns error when permission is denied', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('denied')
      mocks.systemPreferences.askForMediaAccess.mockResolvedValue(false)

      const result = await capture.handle({
        out: '/tmp/capture.png'
      })

      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/permission/)
    })

    it('returns error when getSources fails', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.desktopCapturer.getSources.mockRejectedValue(new Error('getSources failed'))

      const result = await capture.handle({
        out: '/tmp/capture.png'
      })

      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/getSources|failed/)
    })

    it('returns error when writeFile fails', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          displayId: 'screen:0',
          name: 'Built-in Display',
          type: 'screen',
          thumbnail: { toPNG: () => validPng }
        }
      ])
      mocks.writeFile.mockImplementation((path, buffer, callback) => {
        callback(new Error('write failed'))
      })

      const result = await capture.handle({
        out: '/tmp/capture.png'
      })

      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/write|failed/)
    })

    it('picks source based on request', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      const appSource = { id: 'window:1', name: 'Finder', type: 'window', thumbnail: { toPNG: () => validPng } }
      mocks.desktopCapturer.getSources.mockResolvedValue([
        { id: 'screen:0', name: 'Display', type: 'screen', displayId: 'screen:0', thumbnail: { toPNG: () => validPng } },
        appSource
      ])

      const result = await capture.handle({
        out: '/tmp/capture.png',
        app: 'Finder'
      })

      expect(result.ok).toBe(true)
      expect(result.note).toMatch(/Finder/)
    })

    it('includes picked source note in success response', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.desktopCapturer.getSources.mockResolvedValue([
        { id: 'screen:0', name: 'Display', type: 'screen', thumbnail: { toPNG: () => Buffer.from([0x89, 0x50, 0x4e, 0x47]) } }
      ])

      const result = await capture.handle({
        out: '/tmp/capture.png'
      })

      expect(result.ok).toBe(true)
      expect(result.note).toBeDefined()
      expect(result.note).toMatch(/picked/)
    })

    it('uses real source display bounds for rect validation, not hardcoded 1920x1080', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.screen.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { x: 0, y: 0, width: 2560, height: 1440 }, scaleFactor: 1 }
      ])

      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          display_id: '1',
          name: '4K Display',
          type: 'screen',
          thumbnail: { toPNG: () => validPng }
        }
      ])

      // This rect would be valid on 2560x1440 but invalid on 1920x1080
      const result = await capture.handle({
        out: '/tmp/capture.png',
        rect: { x: 0, y: 0, width: 2560, height: 1440 }
      })

      expect(result.ok).toBe(true)
      expect(result.size).toBe('2560x1440')
    })

    it('matches display_id from source (string) to Display.id (number)', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.screen.getAllDisplays.mockReturnValue([
        { id: 2, bounds: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 1 }
      ])

      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          display_id: '2',
          name: 'Display 2',
          type: 'screen',
          thumbnail: { toPNG: () => validPng }
        }
      ])

      const result = await capture.handle({
        out: '/tmp/capture.png',
        rect: { x: 0, y: 0, width: 1920, height: 1080 }
      })

      expect(result.ok).toBe(true)
    })

    it('multiplies display bounds by scaleFactor for Retina display accuracy', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.screen.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 2 }
      ])

      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          display_id: '1',
          name: 'Retina Display',
          type: 'screen',
          thumbnail: { toPNG: () => validPng }
        }
      ])

      // With scaleFactor 2, the actual device pixels are 3840x2160
      const result = await capture.handle({
        out: '/tmp/capture.png',
        rect: { x: 0, y: 0, width: 3840, height: 2160 }
      })

      expect(result.ok).toBe(true)
      expect(result.size).toBe('3840x2160')
    })

    it('rejects rect that exceeds display bounds', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.screen.getAllDisplays.mockReturnValue([
        { id: 'screen:0', bounds: { x: 0, y: 0, width: 1920, height: 1080 } }
      ])

      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          displayId: 'screen:0',
          name: 'Display',
          type: 'screen',
          thumbnail: { toPNG: () => Buffer.from([0x89, 0x50, 0x4e, 0x47]) }
        }
      ])

      const result = await capture.handle({
        out: '/tmp/capture.png',
        rect: { x: 0, y: 0, width: 2560, height: 1440 }
      })

      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/exceed|bounds/)
    })

    it('returns error when permission check fails', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('denied')

      const result = await capture.handle({
        out: '/tmp/capture.png'
      })

      expect(result.ok).toBe(false)
      expect(result.reason).toMatch(/permission/)
    })

    it('handles dedicated permission check request', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')

      const result = await capture.handle({ check: true })

      expect(result.ok).toBe(true)
      expect(mocks.desktopCapturer.getSources).not.toHaveBeenCalled()
    })

    it('actually crops the thumbnail when rect is specified', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      const croppedPng = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0xaa, 0xbb])

      const mockThumbnail = {
        toPNG: vi.fn().mockReturnValue(validPng),
        crop: vi.fn().mockReturnValue({
          toPNG: vi.fn().mockReturnValue(croppedPng)
        })
      }

      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          display_id: '1',
          name: 'Display',
          type: 'screen',
          thumbnail: mockThumbnail
        }
      ])

      let capturedData
      mocks.writeFile.mockImplementation((path, buffer, callback) => {
        capturedData = buffer
        callback(null)
      })

      const result = await capture.handle({
        out: '/tmp/capture.png',
        rect: { x: 100, y: 100, width: 640, height: 480 }
      })

      expect(result.ok).toBe(true)
      expect(mockThumbnail.crop).toHaveBeenCalledWith({ x: 100, y: 100, width: 640, height: 480 })
      expect(capturedData).toEqual(croppedPng)
      expect(result.size).toBe('640x480')
    })

    it('does not crop when rect matches full source', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])

      const mockThumbnail = {
        toPNG: vi.fn().mockReturnValue(validPng),
        crop: vi.fn()
      }

      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          display_id: '1',
          name: 'Display',
          type: 'screen',
          thumbnail: mockThumbnail
        }
      ])

      let capturedData
      mocks.writeFile.mockImplementation((path, buffer, callback) => {
        capturedData = buffer
        callback(null)
      })

      const result = await capture.handle({
        out: '/tmp/capture.png',
        rect: { x: 0, y: 0, width: 1920, height: 1080 }
      })

      expect(result.ok).toBe(true)
      expect(mockThumbnail.crop).not.toHaveBeenCalled()
      expect(capturedData).toEqual(validPng)
    })

    it('thumbnailSize uses display scaleFactor for Retina accuracy', async () => {
      mocks.systemPreferences.getMediaAccessStatus.mockReturnValue('granted')
      mocks.screen.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 2 }
      ])

      const validPng = Buffer.from([0x89, 0x50, 0x4e, 0x47])
      mocks.desktopCapturer.getSources.mockResolvedValue([
        {
          id: 'screen:0',
          display_id: '1',
          name: 'Retina Display',
          type: 'screen',
          thumbnail: { toPNG: () => validPng }
        }
      ])

      await capture.handle({
        out: '/tmp/capture.png'
      })

      // Verify that getSources was called with device pixels (3840x2160) not logical points (1920x1080)
      expect(mocks.desktopCapturer.getSources).toHaveBeenCalledWith({
        types: ['screen', 'window'],
        thumbnailSize: { width: 3840, height: 2160 }
      })
    })
  })
})
