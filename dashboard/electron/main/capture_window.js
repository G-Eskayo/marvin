import { promisify } from 'util'
import { parseCaptureRequest, pickSource, validateRect } from './capture.js'

// Electron glue for screen capture (dependency-injected factory, mirroring show_window.js):
// receives Electron APIs and returns { handle, checkPermission } for the refresh server to call.
export function createCapture({ desktopCapturer, systemPreferences, screen, writeFile }) {
  const writeFileAsync = promisify(writeFile)

  async function checkPermission() {
    // macOS screen capture permission check. On other platforms, assume granted.
    // Electron 10+ supports 'screen' directly; fall back to assuming granted on older versions.
    const status = systemPreferences.getMediaAccessStatus?.('screen')
    if (status === 'granted' || !status) {
      return { ok: true }
    }
    if (status === 'denied') {
      return { ok: false, reason: 'Screen capture permission denied' }
    }
    // 'unknown' or other status: ask
    const granted = await systemPreferences.askForMediaAccess?.('screen')
    if (!granted) return { ok: false, reason: 'Screen capture permission denied' }
    return { ok: true }
  }

  async function handle(body) {
    // Parse the request first to validate it before checking permission
    const parsed = parseCaptureRequest(body)
    if (!parsed.ok) return parsed
    const req = parsed.req

    // Handle dedicated permission-check request
    if (req.check === true) {
      const perm = await checkPermission()
      return perm
    }

    // Check permission
    const perm = await checkPermission()
    if (!perm.ok) return perm

    // Get available sources
    let sources
    try {
      const display = screen?.getAllDisplays?.()[0] || { bounds: { width: 1920, height: 1080 }, scaleFactor: 1 }
      const scale = display.scaleFactor || 1
      sources = await desktopCapturer.getSources({
        types: ['screen', 'window'],
        thumbnailSize: { width: Math.floor(display.bounds.width * scale), height: Math.floor(display.bounds.height * scale) }
      })
    } catch (err) {
      return { ok: false, reason: `getSources failed: ${err?.message || err}` }
    }

    if (!sources || sources.length === 0) {
      return { ok: false, reason: 'No capture sources available' }
    }

    // Pick the source
    const pick = pickSource(sources, req)
    if (!pick.ok) return pick

    const source = pick.source
    const note = pick.picked

    // Get the source's real bounds from display_id (for screens) or from thumbnail
    // Multiply by scaleFactor to get device pixels (not logical points, which Retina halves).
    let sourceBounds = { width: 1920, height: 1080 }
    if (source.type === 'screen') {
      const displays = screen?.getAllDisplays?.() || []
      const displayId = String(source.display_id || source.displayId || '0')
      const display = displays.find((d) => String(d.id) === displayId)
      if (display?.bounds) {
        const scale = display.scaleFactor || 1
        sourceBounds = {
          width: Math.floor(display.bounds.width * scale),
          height: Math.floor(display.bounds.height * scale)
        }
      }
    } else if (source.thumbnail) {
      const size = source.thumbnail.getSize?.()
      if (size) {
        sourceBounds = { width: size.width, height: size.height }
      }
    }

    // Validate rect against actual source bounds
    const rectValidation = validateRect(req.rect, sourceBounds)
    if (rectValidation.error) return { ok: false, reason: rectValidation.reason }
    const rect = rectValidation

    // Capture using source.thumbnail (which is a nativeImage already cropped to the source)
    let pngBuffer
    try {
      if (!source.thumbnail) {
        return { ok: false, reason: 'Failed to capture: no thumbnail available' }
      }

      let image = source.thumbnail
      // Crop if rect was specified and differs from full source
      if (
        rect.x !== 0 ||
        rect.y !== 0 ||
        rect.width !== sourceBounds.width ||
        rect.height !== sourceBounds.height
      ) {
        // Crop the nativeImage to the requested rect
        image = image.crop?.(rect)
        if (!image) {
          return { ok: false, reason: 'Failed to crop image' }
        }
      }

      pngBuffer = image.toPNG?.()
      if (!pngBuffer) {
        return { ok: false, reason: 'Failed to encode thumbnail as PNG' }
      }
    } catch (err) {
      return { ok: false, reason: `Capture encoding failed: ${err?.message || err}` }
    }

    // Write to file
    try {
      await writeFileAsync(req.out, pngBuffer)
    } catch (err) {
      return { ok: false, reason: `Write failed: ${err?.message || err}` }
    }

    return { ok: true, out: req.out, note, size: `${rect.width}x${rect.height}` }
  }

  return { handle, checkPermission }
}
