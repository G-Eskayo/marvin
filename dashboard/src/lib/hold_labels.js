// Mirrors lib/ticket_policy.py's HOLD_LABELS: pinned/hold/held mean a person has taken the wheel
export const HOLD_LABELS = new Set(['pinned', 'hold', 'held'])

export function isHeld(labels) {
  if (!labels) return false
  return labels.some((l) => HOLD_LABELS.has(l))
}
