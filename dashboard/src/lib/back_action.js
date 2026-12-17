// Detect back-navigation actions from keyboard and mouse, modeled on searchKeyAction/pagerKeyAction.
// Returns 'back' if the event should trigger back navigation, null otherwise.
// Keyboard: Escape (unless in a dialog or typing in an editable field) or Cmd+[ (never when modifiers conflict or while editing).
// Pointer: button === 3 (right-click back button in browsers).
export function backAction(event, { hasDialog = false, isEditable = false } = {}) {
  if (!event) return null
  if (event.key === 'Escape') {
    return !hasDialog && !isEditable ? 'back' : null
  }
  if (event.metaKey && event.key === '[') {
    if (event.ctrlKey || event.altKey || event.shiftKey || isEditable) return null
    return 'back'
  }
  return null
}

// Pointer variant: button === 3 is the browser's back button.
export function backActionPointer(event) {
  if (!event) return null
  return event.button === 3 ? 'back' : null
}
