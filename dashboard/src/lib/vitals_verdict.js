// Derivation of UI copy from health status (marvin#1260): verdict age, source lines, stale banner text,
// no-data sub-cases. Pure functions, no fs/registry reads, all data comes from copy metadata.

function ageLabel(ageMin) {
  if (ageMin === null || !Number.isFinite(ageMin)) return null
  if (ageMin < 1) return 'just now'
  if (ageMin < 60) return `${Math.round(ageMin)} min ago`
  if (ageMin < 1440) return `${Math.round(ageMin / 60)} h ago`
  return `${Math.round(ageMin / 1440)} days ago`
}

export function verdictAge(copy) {
  if (!copy || copy.ageS === null || !Number.isFinite(copy.ageS)) return null
  return Math.round(copy.ageS / 60)
}

// "From `<Mac>`, as of `<age>`," per CONTEXT.md wording
export function sourceLineCopy(copy) {
  if (!copy) return null
  const ageMin = verdictAge(copy)
  const age = ageLabel(ageMin)
  const mac = copy.hostLabel || 'unknown Mac'
  return age ? `From ${mac}, as of ${age}` : `From ${mac}`
}

// Producer-unreachable vs. sweep-hasn't-run text, with icon+text amber color
export function staleBannerCopy(copy) {
  if (!copy || !copy.stale) return null
  if (copy.producerUnreachable) return { text: 'Producer unreachable', icon: 'warning' }
  return { text: 'No recent sweep', icon: 'warning' }
}

// Missing/legacy/producer-unreachable sub-cases, never shown with green/red/yellow overall
export function noDataLineCopy(copy) {
  if (!copy) return null
  if (copy.missing) return 'No snapshot yet'
  if (copy.legacy) return 'Snapshot is outdated'
  if (copy.producerUnreachable) return 'Producer unreachable'
  return null
}
