// Pure logic for health graph visualization: state classification, clustering, styling, drill-down model.
// No I/O, no network, no side effects — fed fixtures, so tests are deterministic.

// State classification: maps the data to one of 6 canonical states.
export const STATE = {
  CALLED_EXPECTED: 'called-expected',
  CALLED_UNEXPECTED: 'called-unexpected',
  MISSED: 'missed',
  FAILED: 'failed',
  UNMONITORED: 'unmonitored',
  STALE: 'stale',
}

// Severity severity level, independent of state.
export const SEVERITY = {
  RED: 'red',
  YELLOW: 'yellow',
  GREEN: 'green',
  UNKNOWN: 'unknown',
  ASLEEP: 'asleep',
  UNMONITORED: 'unmonitored',
}

// State group tier, name and label for display
export const STATE_GROUP_ORDER = ['red', 'yellow', 'green', 'other']

export const STATE_GROUP_LABEL = {
  red: 'Failed',
  yellow: 'Needs a look',
  green: 'Fine',
  other: 'Other',
}

// Shape + icon pairs for colour-blind safety: each state has a unique visual signature
// independent of colour, so no two states collapse to the same mark.
export const STATE_STYLE = {
  [STATE.CALLED_EXPECTED]: { severity: SEVERITY.GREEN, shape: 'circle', icon: '✓', label: 'Called (expected)' },
  [STATE.CALLED_UNEXPECTED]: { severity: SEVERITY.YELLOW, shape: 'diamond', icon: '⚠', label: 'Called (unexpected)' },
  [STATE.MISSED]: { severity: SEVERITY.YELLOW, shape: 'square', icon: '◯', label: 'Missed' },
  [STATE.FAILED]: { severity: SEVERITY.RED, shape: 'circle', icon: '✕', label: 'Failed' },
  [STATE.UNMONITORED]: { severity: SEVERITY.UNMONITORED, shape: 'square', icon: '—', label: 'Unmonitored' },
  [STATE.STALE]: { severity: SEVERITY.UNKNOWN, shape: 'circle', icon: '?', label: 'Stale (data gap)' },
}

// Classify a single node based on its data: timestamp staleness, trigger presence, outcome.
// Falls back to UNKNOWN for missing fields, never throws.
export function classifyNode(node, now = Date.now()) {
  if (!node) return { state: STATE.UNMONITORED, severity: SEVERITY.UNMONITORED }

  const { called, trigger, outcome, checked_at, tolerance_ms } = node
  const staleness_ms = now - (checked_at ? new Date(checked_at).getTime() : 0)
  const isStale = tolerance_ms && staleness_ms > tolerance_ms

  if (isStale) return { state: STATE.STALE, severity: SEVERITY.UNKNOWN }

  if (called === undefined) {
    return { state: STATE.UNMONITORED, severity: SEVERITY.UNMONITORED }
  }

  if (!called) {
    return trigger ? { state: STATE.MISSED, severity: SEVERITY.YELLOW } : { state: STATE.UNMONITORED, severity: SEVERITY.UNMONITORED }
  }

  // called === true
  if (outcome === 'success') {
    return { state: STATE.CALLED_EXPECTED, severity: SEVERITY.GREEN }
  }
  if (outcome === 'failed') {
    return { state: STATE.FAILED, severity: SEVERITY.RED }
  }

  return { state: STATE.CALLED_UNEXPECTED, severity: SEVERITY.YELLOW }
}

// source() helper: label every number with its real file, or "not enough data yet" if missing.
export function source(value, sourceFile = null) {
  if (sourceFile === null) return 'not enough data yet'
  return { value, source: sourceFile }
}

// Drill-down levels model: whole graph → module tree → check history → failing step.
export function getDrilldownLevel(currentLevel = 0) {
  const levels = [
    { name: 'whole-graph', title: 'Health graph' },
    { name: 'module-tree', title: 'Module tree' },
    { name: 'check-history', title: 'Check history' },
    { name: 'failing-step', title: 'Failing step' },
  ]
  return levels[Math.min(currentLevel, levels.length - 1)] || levels[0]
}

// Stale node desaturation: apply staleness gradient per CONTEXT.md "Staleness gradient" rule.
// Only desaturate if actually stale (staleness_ms > tolerance_ms).
export function desaturateForStaleness(node, now = Date.now()) {
  if (!node || !node.checked_at || !node.tolerance_ms) return 1.0

  const staleness_ms = now - new Date(node.checked_at).getTime()
  const tolerance_ms = node.tolerance_ms

  // Only apply gradient if stale
  if (staleness_ms <= tolerance_ms) return 1.0

  const fraction = Math.min((staleness_ms - tolerance_ms) / tolerance_ms, 1.0)
  // 100% stale = 20% opacity at minimum
  return Math.max(1.0 - (fraction * 0.8), 0.2)
}

// Render hint for narrowness: flag if width < 900px for layout adjustments.
export function isNarrowWidth(width = 900) {
  return width < 900
}

// Validate fixture: catch malformed records early with explicit "unknown" fallback.
export function validateNode(node) {
  return {
    ...node,
    cause: node.cause || 'unknown',
    timestamp: node.timestamp || null,
    trigger: node.trigger || null,
    checked_at: node.checked_at || null,
    tolerance_ms: node.tolerance_ms || null,
    called: node.called !== undefined ? node.called : null,
    outcome: node.outcome || null,
  }
}

// Empty state check: zero nodes/edges renders a named empty state, never blank or crash.
export function getEmptyState() {
  return {
    _isEmpty: true,
    message: 'No data yet',
    detail: 'The graph will appear here once checks start running.',
  }
}

// Level 2 (check history): the first real node, or the named empty state. Never an invented node.
export function detailNode(nodes) {
  return nodes && nodes.length ? { node: nodes[0] } : { empty: getEmptyState() }
}

// Level 3 (failing step): the first node that failed; the empty state with no nodes; and a named "none" when nothing
// failed, rather than a passing node shown as "Check failed: success".
export function failingStep(nodes, now = Date.now()) {
  if (!nodes || !nodes.length) return { empty: getEmptyState() }
  const node = nodes.find((n) => classifyNode(n, now).severity === SEVERITY.RED)
  return node ? { node } : { none: { message: 'No failing step', detail: 'Nothing here failed: every check passed or has not run yet.' } }
}

// Timeline view: red first, then yellow, green and everything else (stale, unmonitored); newest first
// inside each, undated last. Empty groups are left out.
export function timelineBySeverity(nodes, now = Date.now()) {
  const groups = Object.fromEntries(STATE_GROUP_ORDER.map((k) => [k, []]))
  for (const n of nodes || []) {
    const sev = classifyNode(n, now).severity
    groups[STATE_GROUP_ORDER.includes(sev) ? sev : 'other'].push(n)
  }
  const t = (n) => (n.checked_at ? Date.parse(n.checked_at) : -Infinity)
  return STATE_GROUP_ORDER.filter((k) => groups[k].length).map((severity) => ({ severity, nodes: [...groups[severity]].sort((a, b) => t(b) - t(a)) }))
}

// Direction B: a tree by module. The module is the id before its first dash (graphify-query → graphify), the nearest
// stand-in for a file in fixtures that carry none. Modules sort by tier (Failed > Needs look > Fine > Stale/unmonitored),
// then by newest failure timestamp within tier, then by module name. Groups returned sorted by same tier order.
export function groupByModule(nodes, now = Date.now()) {
  const byModule = new Map()
  for (const n of nodes || []) {
    const module = String(n.id ?? '').split('-')[0] || '(no id)'
    if (!byModule.has(module)) byModule.set(module, [])
    byModule.get(module).push(n)
  }

  // Build module records with groups
  const modules = Array.from(byModule.entries()).map(([module, members]) => {
    const groups = timelineBySeverity(members, now)
    return { module, nodes: members, groups }
  })

  // Sort by tier (via top group) → newest in top tier → name
  const tierOrder = { red: 0, yellow: 1, green: 2, other: 3 }
  modules.sort((a, b) => {
    const aTier = tierOrder[a.groups[0]?.severity] ?? 3
    const bTier = tierOrder[b.groups[0]?.severity] ?? 3
    if (aTier !== bTier) return aTier - bTier

    // Newest first within same tier
    const aNewest = a.groups[0]?.nodes?.[0]?.checked_at ? Date.parse(a.groups[0].nodes[0].checked_at) : -Infinity
    const bNewest = b.groups[0]?.nodes?.[0]?.checked_at ? Date.parse(b.groups[0].nodes[0].checked_at) : -Infinity
    if (aNewest !== bNewest) return bNewest - aNewest

    // Then by name
    return a.module.localeCompare(b.module)
  })

  return modules
}

// Module counts line: formats a grouped-by-tier summary like "2 failed · 1 needs a look · 14 fine"
export function moduleCountsLine(groups) {
  if (!groups || groups.length === 0) return getEmptyState().message

  const counts = {}
  for (const group of groups) {
    if (!group.nodes || group.nodes.length === 0) continue
    const severity = group.severity
    counts[severity] = (counts[severity] || 0) + group.nodes.length
  }

  const parts = []
  for (const severity of STATE_GROUP_ORDER) {
    if (counts[severity]) {
      const label = STATE_GROUP_LABEL[severity].toLowerCase()
      parts.push(`${counts[severity]} ${label}`)
    }
  }

  return parts.length > 0 ? parts.join(' · ') : getEmptyState().message
}
