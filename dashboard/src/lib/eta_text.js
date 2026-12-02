// Format ETA estimates as readable text for display.

export function formatMs(ms) {
  if (!ms) return null
  if (ms < 60_000) return `${Math.round(ms / 1000)}s`
  if (ms < 3600_000) return `${Math.round(ms / 60_000)}m`
  return `${Math.round(ms / 3600_000)}h ${Math.round((ms % 3600_000) / 60_000)}m`
}

export function etaText(estimate, section) {
  if (!estimate || estimate.error) return null

  const { at_stage, start_ms, build_ms, review_ms, total_ms, confidence } = estimate

  let text = ''
  if (at_stage === 'done') {
    text = '✓ Done'
  } else if (at_stage === 'building') {
    const remaining = build_ms ? formatMs(build_ms) : '?'
    text = `Building… ${remaining}`
  } else if (at_stage === 'reviewing' || section === 'pr-review') {
    const remaining = review_ms ? formatMs(review_ms) : '?'
    text = `Review… ${remaining}`
  } else if (at_stage === 'queued') {
    const startIn = start_ms ? formatMs(start_ms) : '?'
    text = `Queued: ${startIn} → ${total_ms ? formatMs(total_ms) : '?'}`
  }

  if (text && confidence && confidence !== 'high') {
    text += ` (${confidence})`
  }

  return text
}

export function etaFor(item, etaMap, now = Date.now()) {
  if (!item || !item.repo || !item.number) return null
  const key = `${item.repo}#${item.number}`
  return etaMap?.[key]
}
