import { realpathSync, writeFileSync, lstatSync } from 'fs'
import { dirname, basename } from 'path'
import { captureWindow } from './capture_window.js'

// HTTP-facing handler: validates the request body, calls captureWindow, and writes the PNG.
// Request body: { window|app|rect|screen: ..., out: <absolute-path> }
// Response: { ok: true, path, bytes, used } or { ok: false, reason }

export async function handleCapture(body, {
  desktopCapturer,
  screen,
  systemPreferences,
  realpathFn = realpathSync,
  writeFn = writeFileSync,
  statFn = lstatSync
} = {}) {
  if (!body || typeof body !== 'object') {
    return { ok: false, reason: 'Request body must be a JSON object' }
  }

  // Validate that exactly one selector is present
  const selectors = ['window', 'app', 'rect', 'screen']
  const count = selectors.filter(k => body[k] != null).length
  if (count !== 1) {
    return { ok: false, reason: 'Exactly one selector is required: window, app, rect, or screen' }
  }

  // Validate out path
  if (typeof body.out !== 'string' || !body.out.trim()) {
    return { ok: false, reason: 'out must be a non-empty absolute path' }
  }

  const outPath = body.out.trim()
  if (!outPath.startsWith('/')) {
    return { ok: false, reason: 'out must be an absolute path' }
  }

  // Resolve the real path
  let realPath
  try {
    realPath = realpathFn(dirname(outPath)) + '/' + basename(outPath)
  } catch (err) {
    return { ok: false, reason: `Could not resolve out path: ${err?.message || err}` }
  }

  // Check for existing symlink at the output path
  if (body.out !== realPath) {
    try {
      const stat = statFn(outPath)
      if (stat.isSymbolicLink?.()) {
        return { ok: false, reason: 'out is a symlink; refusing to overwrite it' }
      }
    } catch (err) {
      // File doesn't exist or can't be stat'd, that's fine
    }
  }

  // Perform the capture
  const selector = {}
  for (const key of selectors) {
    if (body[key] != null) {
      selector[key] = body[key]
      break
    }
  }

  const captureResult = await captureWindow({
    selector,
    desktopCapturer,
    screen,
    systemPreferences
  })

  if (!captureResult.ok) {
    return { ok: false, reason: captureResult.reason }
  }

  // Write the PNG with mode 0600 (user read/write only)
  try {
    writeFn(realPath, captureResult.buffer, { mode: 0o600 })
  } catch (err) {
    return { ok: false, reason: `Could not write PNG: ${err?.message || err}` }
  }

  return {
    ok: true,
    path: realPath,
    bytes: captureResult.buffer?.length || 0,
    width: captureResult.width,
    height: captureResult.height,
    used: captureResult.pickedLabel
  }
}
