import { useEffect } from 'react'

export function BackButton({ onBack, label = 'Back' }) {
  return (
    <button onClick={onBack} className="text-sm text-neutral-400 hover:text-neutral-200">
      ← {label}
    </button>
  )
}

export function useBackShortcuts(onBack) {
  useEffect(() => {
    const handleKeyDown = (e) => {
      // Skip if there's an open dialog or focused editable element
      if (document.querySelector('[role="dialog"]')) return
      if (['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return
      if (document.activeElement?.contentEditable === 'true') return

      if (e.key === 'Escape') {
        e.preventDefault()
        onBack()
      } else if (e.metaKey && e.key === '[') {
        e.preventDefault()
        onBack()
      }
    }

    const handlePointerUp = (e) => {
      // Right-click (button === 2 is right-click on mouseup, but we also check button === 3 for compatibility)
      if (e.button === 3) {
        e.preventDefault()
        onBack()
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    window.addEventListener('pointerup', handlePointerUp)

    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('pointerup', handlePointerUp)
    }
  }, [onBack])
}
