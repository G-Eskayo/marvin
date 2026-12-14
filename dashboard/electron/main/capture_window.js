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
    // Any status other than 'granted' (including 'denied', 'not-determined', 'restricted') is treated as not-granted
    return { ok: false, reason: 'Screen capture permission denied — System Settings → Privacy & Security → Screen Recording' }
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
      // Get the largest display to request appropriately-sized thumbnails
      const displays = screen?.getAllDisplays?.() || [{ bounds: { width: 1920, height: 1080 }, scaleFactor: 1 }]
      let maxWidth = 0, maxHeight = 0
      for (const d of displays) {
        const scale = d.scaleFactor || 1
        const w = Math.floor(d.bounds.width * scale)
        const h = Math.floor(d.bounds.height * scale)
        if (w > maxWidth) maxWidth = w
        if (h > maxHeight) maxHeight = h
      }
      sources = await desktopCapturer.getSources({
        types: ['screen', 'window'],
        thumbnailSize: { width: maxWidth || 1920, height: maxHeight || 1080 }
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

    // Get the source's real bounds from the thumbnail (ground truth for what was actually captured)
    let sourceBounds = { width: 1920, height: 1080 }
    if (source.thumbnail) {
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
