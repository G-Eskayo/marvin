import { readSaved, writeSaved } from './saved_state.js'

export function draftKey(component, field) {
  return `draft:${component}:${field}`
}

export function restoreDraft(storage, component, field) {
  const saved = readSaved(storage, draftKey(component, field))
  return saved?.value || ''
}

export function saveDraft(storage, component, field, text, now = Date.now()) {
  if (text) {
    writeSaved(storage, draftKey(component, field), text, now)
  } else {
    clearDraft(storage, component, field)
  }
}

export function clearDraft(storage, component, field) {
  try {
    storage?.removeItem(draftKey(component, field))
  } catch {
    // quota or a private window
  }
}
