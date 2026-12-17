import { useEffect } from 'react'
import { backAction, backActionPointer } from '../lib/back_action.js'

// Render a styled back button. `label` determines the text: "← Back to X".
// Accepts additional props (className, data-testid, etc.) and merges them with base styling.
export function BackButton({ onBack, label = 'back', className = '', ...props }) {
  return (
    <button onClick={onBack} type="button" className={`mb-4 text-sm text-neutral-400 hover:text-neutral-200 ${className}`} {...props}>
      ← Back to {label}
    </button>
  )
}

// Hook to register global keyboard and pointer shortcuts for back navigation.
// Calls `onBack()` only on a valid back action (Escape, Cmd+[, browser back button).
// Respects dialog state (Escape only works outside dialogs) and editable state (Escape closes edits, not the view).
export function useBackShortcuts(onBack) {
  useEffect(() => {
    const handleKeyDown = (e) => {
      const hasDialog = !!document.querySelector('[role="dialog"]')
      const isEditable = document.activeElement?.contentEditable === 'true' || document.activeElement?.tagName === 'INPUT' || document.activeElement?.tagName === 'TEXTAREA'
      const action = backAction(e, { hasDialog, isEditable })
      if (action === 'back') {
        e.preventDefault()
        onBack()
      }
    }

    const handlePointerUp = (e) => {
      const action = backActionPointer(e)
      if (action === 'back') {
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
