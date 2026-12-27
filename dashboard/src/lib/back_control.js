const EDITABLE_TAGS = new Set(['INPUT', 'TEXTAREA'])

function isEditableTarget(target) {
  if (!target) return false
  if (EDITABLE_TAGS.has(target.tagName)) return true
  if (target.contentEditable === 'true') return true
  if (target.isContentEditable) return true
  return false
}

export function isBackEvent(e) {
  if (!e || !e.key) return false
  // Only Escape closes a view. Backspace shouldn't be a back key because typing in
  // any input loses the text. Skip if already prevented, or if the browser is composing (IME).
  return e.key === 'Escape' && !e.defaultPrevented && !e.isComposing
}

export function shouldTriggerBack(e, { modalOpen = false } = {}) {
  return !modalOpen && !isEditableTarget(e.target) && isBackEvent(e)
}
