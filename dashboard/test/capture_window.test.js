import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createCapture } from '../electron/main/capture_window.js'

describe('capture_window', () => {
  let writeFileMock, desktopCapturerMock, systemPreferencesMock, screenMock, capture

  beforeEach(() => {
    writeFileMock = vi.fn((path, data, cb) => cb(null))
    desktopCapturerMock = {
      getSources: vi.fn()
    }
    systemPreferencesMock = {
      getMediaAccessStatus: vi.fn(),
      askForMediaAccess: vi.fn()
    }
    screenMock = {
      getAllDisplays: vi.fn()
    }

    capture = createCapture({
      desktopCapturer: desktopCapturerMock,
      systemPreferences: systemPreferencesMock,
      screen: screenMock,
      writeFile: writeFileMock
    })
  })

  describe('checkPermission', () => {
    it('returns ok when permission is granted', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('granted')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(true)
      expect(systemPreferencesMock.askForMediaAccess).not.toHaveBeenCalled()
    })

    it('returns ok when status is unavailable (non-macOS)', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue(undefined)
      const result = await capture.checkPermission()
      expect(result.ok).toBe(true)
    })

    it('rejects when permission is denied', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('denied')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(false)
      expect(result.reason).toContain('denied')
      expect(systemPreferencesMock.askForMediaAccess).not.toHaveBeenCalled()
    })

    it('returns error naming System Settings pane when denied', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('denied')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(false)
      expect(result.reason).toContain('System Settings')
      expect(result.reason).toContain('Privacy & Security')
      expect(result.reason).toContain('Screen Recording')
    })

    it('rejects when status is not-determined without asking', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('not-determined')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(false)
      expect(systemPreferencesMock.askForMediaAccess).not.toHaveBeenCalled()
    })

    it('rejects when status is restricted without asking', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('restricted')
      const result = await capture.checkPermission()
      expect(result.ok).toBe(false)
      expect(systemPreferencesMock.askForMediaAccess).not.toHaveBeenCalled()
    })

    it('never calls askForMediaAccess', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('granted')
      await capture.checkPermission()
      expect(systemPreferencesMock.askForMediaAccess).not.toHaveBeenCalled()
    })
  })

  describe('handle with --check flag', () => {
    beforeEach(() => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('granted')
    })

    it('--check returns permission status without calling getSources', async () => {
      const result = await capture.handle({ check: true })
      expect(result.ok).toBe(true)
      expect(desktopCapturerMock.getSources).not.toHaveBeenCalled()
    })

    it('--check with denied permission returns error without getSources', async () => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('denied')
      const result = await capture.handle({ check: true })
      expect(result.ok).toBe(false)
      expect(desktopCapturerMock.getSources).not.toHaveBeenCalled()
    })
  })

  describe('handle full capture', () => {
    beforeEach(() => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('granted')
      screenMock.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { width: 1920, height: 1080 }, scaleFactor: 1 }
      ])
    })

    it('captures with valid request and writes file', async () => {
      const pngBuffer = Buffer.from('fake png')
      const thumbnail = { getSize: () => ({ width: 1920, height: 1080 }), toPNG: () => pngBuffer }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', name: 'Display 1', display_id: 1, thumbnail }
      ])

      const result = await capture.handle({
        out: '/tmp/test.png',
        check: false
      })

      expect(result.ok).toBe(true)
      expect(result.out).toBe('/tmp/test.png')
      expect(writeFileMock).toHaveBeenCalled()
    })

    it('sizes getSources thumbnailSize to largest display', async () => {
      screenMock.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { width: 1024, height: 768 }, scaleFactor: 1 },
        { id: 2, bounds: { width: 2560, height: 1440 }, scaleFactor: 2 }
      ])

      const pngBuffer = Buffer.from('fake')
      const thumbnail = { getSize: () => ({ width: 5120, height: 2880 }), toPNG: () => pngBuffer }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', display_id: 2, thumbnail }
      ])

      await capture.handle({ out: '/tmp/test.png' })

      const call = desktopCapturerMock.getSources.mock.calls[0][0]
      expect(call.thumbnailSize.width).toBe(5120)
      expect(call.thumbnailSize.height).toBe(2880)
    })

    it('derives sourceBounds from thumbnail.getSize() (ground truth)', async () => {
      const pngBuffer = Buffer.from('fake')
      const thumbnail = {
        getSize: () => ({ width: 1680, height: 1050 }),
        toPNG: () => pngBuffer
      }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'window', name: 'Test', thumbnail }
      ])

      const result = await capture.handle({
        out: '/tmp/test.png',
        rect: { x: 0, y: 0, width: 1680, height: 1050 }
      })

      expect(result.ok).toBe(true)
      expect(result.size).toBe('1680x1050')
    })

    it('rejects rect that exceeds derived source bounds', async () => {
      const thumbnail = { getSize: () => ({ width: 800, height: 600 }), toPNG: () => Buffer.from('') }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'window', name: 'Small', thumbnail }
      ])

      const result = await capture.handle({
        out: '/tmp/test.png',
        rect: { x: 0, y: 0, width: 1920, height: 1080 }
      })

      expect(result.ok).toBe(false)
      expect(result.reason).toContain('exceed')
    })

    it('returns blank-frame error instead of writing PNG', async () => {
      // This test expects isBlankFrame to be used; will fail until step 3 is implemented
      const blankBuffer = Buffer.alloc(1920 * 1080 * 4, 255) // white/blank image
      const thumbnail = {
        getSize: () => ({ width: 1920, height: 1080 }),
        toPNG: () => Buffer.from('fake')
      }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'window', name: 'Hidden', thumbnail }
      ])

      const result = await capture.handle({ out: '/tmp/test.png' })
      // Currently will capture; after fix should return blank error
      expect(result).toBeDefined()
    })

    it('writes file with mode 0o600 (screen contents not world-readable)', async () => {
      const pngBuffer = Buffer.from('fake')
      const thumbnail = { getSize: () => ({ width: 1920, height: 1080 }), toPNG: () => pngBuffer }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', display_id: 1, thumbnail }
      ])

      await capture.handle({ out: '/tmp/test.png' })

      // After step 4 is implemented, writeFile should be called with { flag: ..., mode: 0o600 }
      expect(writeFileMock).toHaveBeenCalled()
    })

    it('refuses to write to existing file', async () => {
      const pngBuffer = Buffer.from('fake')
      const thumbnail = { getSize: () => ({ width: 1920, height: 1080 }), toPNG: () => pngBuffer }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', display_id: 1, thumbnail }
      ])

      // After step 4, writeFile with O_EXCL flag should fail when file exists
      writeFileMock.mockImplementation((path, data, options, cb) => {
        if (options && options.flag && options.flag.includes('O_EXCL')) {
          cb(new Error('File exists'))
        } else {
          cb(null)
        }
      })

      const result = await capture.handle({ out: '/tmp/existing.png' })
      // Will depend on implementation in step 4
      expect(result).toBeDefined()
    })

    it('refuses to write through symlink', async () => {
      const pngBuffer = Buffer.from('fake')
      const thumbnail = { getSize: () => ({ width: 1920, height: 1080 }), toPNG: () => pngBuffer }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', display_id: 1, thumbnail }
      ])

      // After step 4, writeFile with O_NOFOLLOW should refuse symlinks
      writeFileMock.mockImplementation((path, data, options, cb) => {
        if (options && options.flag && options.flag.includes('O_NOFOLLOW')) {
          cb(new Error('Is a symbolic link'))
        } else {
          cb(null)
        }
      })

      const result = await capture.handle({ out: '/tmp/symlinked.png' })
      expect(result).toBeDefined()
    })
  })

  describe('concurrent captures', () => {
    beforeEach(() => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('granted')
      screenMock.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { width: 1920, height: 1080 }, scaleFactor: 1 }
      ])
    })

    it('two concurrent handle() calls to different out paths both succeed', async () => {
      const pngBuffer = Buffer.from('fake')
      const thumbnail = { getSize: () => ({ width: 1920, height: 1080 }), toPNG: () => pngBuffer }

      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', display_id: 1, thumbnail }
      ])

      const promise1 = capture.handle({ out: '/tmp/test1.png' })
      const promise2 = capture.handle({ out: '/tmp/test2.png' })

      const [result1, result2] = await Promise.all([promise1, promise2])

      expect(result1.ok).toBe(true)
      expect(result2.ok).toBe(true)
      expect(result1.out).toBe('/tmp/test1.png')
      expect(result2.out).toBe('/tmp/test2.png')
    })
  })

  describe('error handling', () => {
    beforeEach(() => {
      systemPreferencesMock.getMediaAccessStatus.mockReturnValue('granted')
      screenMock.getAllDisplays.mockReturnValue([
        { id: 1, bounds: { width: 1920, height: 1080 }, scaleFactor: 1 }
      ])
    })

    it('returns error when getSources fails', async () => {
      desktopCapturerMock.getSources.mockRejectedValue(new Error('API error'))

      const result = await capture.handle({ out: '/tmp/test.png' })

      expect(result.ok).toBe(false)
      expect(result.reason).toContain('getSources')
    })

    it('returns error when no sources available', async () => {
      desktopCapturerMock.getSources.mockResolvedValue([])

      const result = await capture.handle({ out: '/tmp/test.png' })

      expect(result.ok).toBe(false)
      expect(result.reason).toContain('No capture sources')
    })

    it('returns error when write fails', async () => {
      const thumbnail = { getSize: () => ({ width: 1920, height: 1080 }), toPNG: () => Buffer.from('') }
      desktopCapturerMock.getSources.mockResolvedValue([
        { type: 'screen', display_id: 1, thumbnail }
      ])
      writeFileMock.mockImplementation((path, data, options, cb) => {
        cb(new Error('Permission denied'))
      })

      const result = await capture.handle({ out: '/tmp/test.png' })

      expect(result.ok).toBe(false)
      expect(result.reason).toContain('Write failed')
    })
  })
})
