// Detect blank frames by quantizing RGBA pixels: sample the buffer, quantize to a small
// color palette, count distinct colors. Fails closed (returns true) on empty/malformed input.
export function isBlankFrame(rgba, opts = {}) {
  if (!rgba || !(rgba instanceof Uint8Array || Buffer.isBuffer(rgba))) return true
  if (rgba.length < 4) return true

  const threshold = opts.threshold ?? 3
  const quantizeBits = opts.quantizeBits ?? 3

  const quantize = (val) => (val >> (8 - quantizeBits)) & ((1 << quantizeBits) - 1)
  const colors = new Set()

  // Sample every Nth pixel (stride to avoid scanning the whole buffer)
  const stride = Math.max(1, Math.floor(rgba.length / 1024))
  for (let i = 0; i < rgba.length; i += stride * 4) {
    const r = quantize(rgba[i])
    const g = quantize(rgba[i + 1])
    const b = quantize(rgba[i + 2])
    colors.add((r << 6) | (g << 3) | b)
  }

  return colors.size < threshold
}

// Find the real content page from a browser window list.
// A fresh Electron window typically shows about:blank first, then loads
// the app. Return the first page with a non-empty URL that isn't devtools.

// Env for the throwaway app copy capture_screenshot.mjs launches (G-Eskayo/marvin#384):
// an ephemeral refresh port so it can never collide with (or stand in for) Gil's
// installed dashboard on 7879, and the evidence-capture flag so its main process
// logs exceptions instead of popping a modal dialog.
export function captureLaunchEnv(baseEnv = {}) {
  const env = {}
  for (const [k, v] of Object.entries(baseEnv)) if (v !== undefined) env[k] = v
  env.MARVIN_DASHBOARD_REFRESH_PORT = '0'
  env.MARVIN_EVIDENCE_CAPTURE = '1'
  return env
}

export function selectContentPage(pages) {
  return pages.find((p) => {
    const url = p.url?.() || ''
    return url && !url.startsWith('devtools://')
  }) || null
}
