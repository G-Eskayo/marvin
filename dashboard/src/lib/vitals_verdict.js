// Health verdict builders for display: age labels, source lines, stale banners, no-data indicators.
// Pure renderer functions; no fs or registry reads. All consume {ageS, host, hostLabel, stale, legacy, producerUnreachable} copy metadata.

export function verdictAge(copy) {
  if (copy?.ageS == null) return null
  if (copy.ageS < 60) return 'just now'
  if (copy.ageS < 3600) return `${Math.floor(copy.ageS / 60)} min ago`
  if (copy.ageS < 2 * 86400) return `${Math.floor(copy.ageS / 3600)} h ago`
  return `${Math.floor(copy.ageS / 86400)} days ago`
}

export function sourceLineCopy(copy) {
  if (!copy || copy.legacy || copy.producerUnreachable) return null
  if (copy.ageS == null) return `From ${copy.hostLabel || copy.host || 'unknown'}, age unknown`
  return `From ${copy.hostLabel || copy.host || 'unknown'}, as of ${verdictAge(copy)}`
}

export function staleBannerCopy(copy) {
  if (!copy || !copy.stale || copy.ageS == null) return null
  const age = verdictAge(copy)
  if (copy.producerUnreachable) return { text: `verdict is ${age} · producer unreachable`, level: 'amber' }
  return { text: `verdict is ${age} · sweep hasn't run`, level: 'amber' }
}

export function noDataLineCopy(copy) {
  if (!copy || copy.ageS != null) return null
  if (copy.producerUnreachable) return 'producer unreachable'
  if (copy.legacy) return 'legacy (untrusted)'
  return 'no data yet'
}
