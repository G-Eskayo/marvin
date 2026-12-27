import { useEffect, useRef } from 'react'
import { takePendingFlash, applyReturnFlash } from '../lib/return_flash.js'

// Hook to handle return-from-drilldown flashing. Attach the ref to the scrollable container
// that holds the rows you want to flash (the grid or list that has [data-return-anchor] children).
// Whenever the container loads, the hook checks for a pending flash key and applies it.
// openKey is a dependency that triggers the effect when the view/container changes.
export function useReturnFlash(openKey) {
  const containerRef = useRef(null)

  useEffect(() => {
    // Take the pending key once and only if the container is ready. If not ready, the
    // next useEffect run will retry. This avoids racing between multiple mounted hooks.
    const key = takePendingFlash(containerRef)
    if (key) {
      // Schedule the flash for after the DOM has settled
      requestAnimationFrame(() => {
        applyReturnFlash(key, containerRef.current)
      })
    }
  }, [openKey])

  return { ref: containerRef }
}
