import path from 'path'

// Allowed root directories for capture output (security: prevent arbitrary file writes).
// Defaults to home dir and /tmp; can be overridden per server instance.
export const DEFAULT_ALLOWED_ROOTS = [
  process.env.HOME || '/tmp',
  '/tmp',
  '/var/tmp'
]

// The request body the CLI posts to /capture, checked and normalised. Returns { ok: true, req } or { ok: false, reason }.
export function parseCaptureRequest(body, allowedRoots = DEFAULT_ALLOWED_ROOTS) {
  const b = body && typeof body === 'object' ? body : {}
  const req = {}

  // Check for dedicated permission-check request (no capture, just permission status)
  if (b.check === true) {
    return { ok: true, req: { check: true } }
  }

  if (b.out == null || typeof b.out !== 'string' || !b.out.trim()) {
    return { ok: false, reason: 'The output path must be specified (--out)' }
  }
  if (!path.isAbsolute(b.out)) {
    return { ok: false, reason: 'The output path must be absolute' }
  }

  // Security: out must be in allowed roots and end with .png
  if (!b.out.endsWith('.png')) {
    return { ok: false, reason: 'Output file must have .png extension' }
  }

  const isAllowed = allowedRoots.some((root) => {
    const absRoot = path.resolve(root)
    const absOut = path.resolve(b.out)
    return absOut.startsWith(absRoot + path.sep) || absOut === absRoot
  })
  if (!isAllowed) {
    return { ok: false, reason: `Output path is not in allowed directories: ${allowedRoots.join(', ')}` }
  }

  req.out = b.out

  if (b.title != null) {
    if (typeof b.title !== 'string') return { ok: false, reason: 'title must be a string' }
    req.title = b.title.trim()
  }

  if (b.app != null) {
    if (typeof b.app !== 'string') return { ok: false, reason: 'app must be a string' }
    req.app = b.app.trim()
  }

  if (b.screen != null) {
    if (!Number.isInteger(b.screen) || b.screen < 0) return { ok: false, reason: 'screen must be a non-negative integer' }
    req.screen = b.screen
  }

  if (b.rect != null) {
    if (typeof b.rect !== 'object' || b.rect === null) return { ok: false, reason: 'rect must be an object' }
    const r = b.rect
    if (r.width != null && (!Number.isInteger(r.width) || r.width <= 0)) return { ok: false, reason: 'rect.width must be a positive dimension' }
    if (r.height != null && (!Number.isInteger(r.height) || r.height <= 0)) return { ok: false, reason: 'rect.height must be a positive dimension' }
    if (r.x != null && (!Number.isInteger(r.x) || r.x < 0)) return { ok: false, reason: 'rect bounds must be non-negative' }
    if (r.y != null && (!Number.isInteger(r.y) || r.y < 0)) return { ok: false, reason: 'rect bounds must be non-negative' }
    req.rect = { ...r }
  }

  return { ok: true, req }
}

// Pick a source (screen or window) from the list deterministically. req can specify screen, app, or title.
// Returns { ok: true, source, picked } or { ok: false, reason }.
export function pickSource(sources, req = {}) {
  if (!Array.isArray(sources) || sources.length === 0) {
    return { ok: false, reason: 'No sources available' }
  }

  if (req.screen != null) {
    const screens = sources.filter((s) => s.type === 'screen')
    if (req.screen >= screens.length) {
      return { ok: false, reason: `screen ${req.screen} not found (${screens.length} available)` }
    }
    return { ok: true, source: screens[req.screen], picked: `picked screen ${req.screen} (screen ${req.screen} of ${sources.length})` }
  }

  if (req.app != null) {
    // Match by window name (which is typically the app name for windows)
    const windows = sources.filter((s) => s.type === 'window' && s.name === req.app)
    if (windows.length === 0) {
      return { ok: false, reason: `app "${req.app}" not found in available windows` }
    }
    const windowIdx = sources.indexOf(windows[0])
    return { ok: true, source: windows[0], picked: `picked "${windows[0].name}" from ${req.app} (window ${windowIdx} of ${sources.length})` }
  }

  if (req.title != null) {
    const windows = sources.filter((s) => s.type === 'window' && s.name === req.title)
    if (windows.length === 0) {
      return { ok: false, reason: `window "${req.title}" not found` }
    }
    const windowIdx = sources.indexOf(windows[0])
    return { ok: true, source: windows[0], picked: `picked window "${req.title}" (window ${windowIdx} of ${sources.length})` }
  }

  // Default: pick first screen, or first window if no screen available
  const screen = sources.find((s) => s.type === 'screen')
  if (screen) {
    const idx = sources.indexOf(screen)
    return { ok: true, source: screen, picked: `picked screen 0 (screen 0 of ${sources.length})` }
  }

  const window = sources.find((s) => s.type === 'window')
  if (window) {
    const idx = sources.indexOf(window)
    return { ok: true, source: window, picked: `picked window "${window.name}" (window ${idx} of ${sources.length})` }
  }

  return { ok: false, reason: 'No screen sources available' }
}

// Validate and merge rect with source dimensions. Returns validated rect or { error: true, reason }.
export function validateRect(rect, sourceBounds) {
  const src = sourceBounds || { width: 1920, height: 1080 }
  const r = rect || {}

  const x = r.x != null ? r.x : 0
  const y = r.y != null ? r.y : 0
  const width = r.width != null ? r.width : src.width
  const height = r.height != null ? r.height : src.height

  if (x < 0 || y < 0) return { error: true, reason: 'rect coordinates cannot be negative' }
  if (width <= 0 || height <= 0) return { error: true, reason: 'rect dimensions must be positive' }
  if (x + width > src.width || y + height > src.height) {
    return { error: true, reason: `rect dimensions exceed source bounds: ${x + width} > ${src.width} or ${y + height} > ${src.height}` }
  }

  return { x, y, width, height }
}
