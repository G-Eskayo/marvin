const FLASH_DURATION_MS = 2000

let pending = null
let consumed = new Set()

// Store a key to flash when its container next mounts or becomes visible.
export function nextReturnFlash(key) {
  if (!key) return
  // Clear consumed set when moving to a new pending key, allowing the same key
  // to flash again on a subsequent drill-down (e.g., open check A, close, open check A again)
  consumed.clear()
  pending = key
}

// Get and consume the pending key once. Must be called by the component that will apply it.
// If containerRef is null/not ready, don't consume yet — let the next render try.
export function takePendingFlash(containerRef) {
  if (!pending || !containerRef?.current || consumed.has(pending)) return null
  const key = pending
  consumed.add(key)
  pending = null
  return key
}

export function applyReturnFlash(key, container) {
  if (!key || !container) return
  const target = container.querySelector(`[data-return-anchor="${key}"]`)
  if (target) {
    flashElement(target)
  }
}

export function flashElement(element, durationMs = FLASH_DURATION_MS) {
  if (!element) return

  // Clear any pending timeout for this element to handle rapid flashes
  if (element._flashTimeout) {
    clearTimeout(element._flashTimeout)
  }

  element.classList.add('return-flash-highlight')
  element.scrollIntoView({ behavior: 'smooth', block: 'center' })

  element._flashTimeout = setTimeout(() => {
    element.classList.remove('return-flash-highlight')
    element._flashTimeout = null
  }, durationMs)
}

// Reset consumed set when pending is cleared (page navigated away).
export function resetFlashState() {
  consumed.clear()
  pending = null
}
