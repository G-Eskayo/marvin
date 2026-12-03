// Redaction for stage view: hide sensitive names, show only shapes and activity.
// This module is used by brain-map (inlined) and dashboard (React components).

const GENERIC_LABELS = {
  memory: 'Skill',
  quality: 'Quality',
  research: 'Research',
  creation: 'Creation',
  continuity: 'Continuity',
  project: 'Project',
  projects: 'Project',
  agents: 'Agent',
  infra: 'Infrastructure',
  'cross-machine': 'Device',
  'ticket': 'Ticket',
  'file': 'File'
}

// Global counter for deduplicating redacted labels (kind + count, like anonymize_machines)
const redactionCounters = {}

// Redact a label based on category and visibility. Returns the original if stage view is not active.
// stageViewActive: boolean indicating whether stage view is on
// name: the original name to potentially redact
// category: the node's category (for generic label selection)
// visibility: for projects, their visibility level
export function redactLabel(stageViewActive, name, category, visibility) {
  if (!stageViewActive) return name

  // Don't redact public projects
  if (category === 'projects' && visibility === 'PUBLIC') return name

  // Redact everything else: map category to generic label with dedup counter
  const count = (redactionCounters[category] = (redactionCounters[category] || 0) + 1)
  const generic = GENERIC_LABELS[category] || 'Item'
  return generic + (count > 1 ? ' ' + count : '')
}

// Reset counters (useful for testing or page reloads)
export function resetRedactionCounters() {
  Object.keys(redactionCounters).forEach(k => delete redactionCounters[k])
}

// Build a tray label: in stage view, drop the filename suffix
export function buildTrayLabel(stageViewActive, node, filename) {
  if (!stageViewActive) {
    return (node.name || node.id) + (filename ? ' · ' + filename.split('/').pop() : '')
  }
  // In stage view, just show the redacted node name, no filename
  return redactLabel(stageViewActive, node.name || node.id, node.cat, node.visibility)
}

// Build an edge label: in stage view, hide the filename
export function buildEdgeLabel(stageViewActive, filename) {
  if (!stageViewActive) return 'touched ' + filename
  return 'File touched'
}
