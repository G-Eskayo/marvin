import { useEffect } from 'react'
import { shouldTriggerBack } from '../lib/back_control.js'
import { isModalOpen } from '../lib/modal_guard.js'

export function useBackControl(onBack) {
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (shouldTriggerBack(e, { modalOpen: isModalOpen() })) {
        e.preventDefault()
        onBack?.()
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [onBack])
}
