// Resolve a row anchor (key + fallback index) against a list, generalizing pager.js's anchor+clamp idiom.
// Pure, testable. `keyOf` extracts the key from each list item (e.g. `(card) => card.number`).
// If the anchor key is found in the list, returns its item. Otherwise returns the item at the clamped
// index (the last saved position, or its nearest neighbor if the list shrank).
export function resolveRowAnchor(list, { key, index }, keyOf) {
  const all = Array.isArray(list) ? list : []
  if (!all.length) return null
  if (key != null) {
    const found = all.find((item) => keyOf(item) === key)
    if (found) return found
  }
  const idx = typeof index === 'number' && Number.isFinite(index) ? Math.trunc(index) : 0
  const clamped = Math.min(all.length - 1, Math.max(0, idx))
  return all[clamped]
}
