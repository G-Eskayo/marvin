// Pure logic for health graph visualization: state classification, clustering, styling, drill-down model.
// No I/O, no network, no side effects — fed fixtures, so tests are deterministic.

// State classification: maps the data to one of 7 canonical states.
export const STATE = {
  CALLED_EXPECTED: 'called-expected',
  CALLED_UNEXPECTED: 'called-unexpected',
  MISSED: 'missed',
  FAILED: 'failed',
  REPEAT_FAILURE_GROUPED_BY_CAUSE: 'repeat-failure-grouped-by-cause',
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

// Shape + icon pairs for colour-blind safety: each state has a unique visual signature
// independent of colour, so no two states collapse to the same mark.
export const STATE_STYLE = {
  [STATE.CALLED_EXPECTED]: { severity: SEVERITY.GREEN, shape: 'circle', icon: '✓', label: 'Called (expected)' },
  [STATE.CALLED_UNEXPECTED]: { severity: SEVERITY.YELLOW, shape: 'diamond', icon: '⚠', label: 'Called (unexpected)' },
  [STATE.MISSED]: { severity: SEVERITY.YELLOW, shape: 'square', icon: '◯', label: 'Missed' },
  [STATE.FAILED]: { severity: SEVERITY.RED, shape: 'circle', icon: '✕', label: 'Failed' },
  [STATE.REPEAT_FAILURE_GROUPED_BY_CAUSE]: { severity: SEVERITY.RED, shape: 'star', icon: '✕×N', label: 'Repeat failure (grouped)' },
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

// Clustering: group nodes if above threshold, return ungrouped if below.
// Exact boundary (threshold, threshold±1) tested.
export function clusterNodes(nodes, threshold = 100) {
  if (!nodes || nodes.length === 0) return []
  if (nodes.length <= threshold) return nodes.map((node, idx) => ({ ...node, _id: idx }))

  // For nodes above threshold, group by cause for readability
  const grouped = {}
  nodes.forEach((node, idx) => {
    const cause = node.cause || 'unknown'
    if (!grouped[cause]) grouped[cause] = []
    grouped[cause].push({ ...node, _id: idx })
  })

  // Return groups as clusters with count
  return Object.entries(grouped).map(([cause, items]) => ({
    _clustered: true,
    cause,
    count: items.length,
    nodes: items,
  }))
}

// Common cause rollup: when all nodes are red, fold into one row with the most common cause.
// Mimics RecentErrors' grouped-by-cause model.
export function rollupAllRed(nodes) {
  if (!nodes || nodes.length === 0) return null

  const allRed = nodes.every(n => classifyNode(n).severity === SEVERITY.RED)
  if (!allRed) return null

  // Count causes
  const causeCounts = {}
  nodes.forEach(n => {
    const cause = n.cause || 'unknown'
    causeCounts[cause] = (causeCounts[cause] || 0) + 1
  })

  const topCause = Object.entries(causeCounts).sort((a, b) => b[1] - a[1])[0]
  return {
    _allRedRollup: true,
    cause: topCause ? topCause[0] : 'unknown',
    totalCount: nodes.length,
    topCauseCount: topCause ? topCause[1] : 0,
  }
}

// source() helper: label every number with its real file, or "not enough data yet" if missing.
export function source(value, sourceFile = null) {
  if (sourceFile === null) return 'not enough data yet'
  return { value, source: sourceFile }
}

// Drill-down levels model: whole graph → cluster/file → node history → failing step.
export function getDrilldownLevel(currentLevel = 0) {
  const levels = [
    { name: 'whole-graph', title: 'Health graph' },
    { name: 'cluster-or-file', title: 'Cluster / File' },
    { name: 'node-history', title: 'Node history' },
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

// Cluster representative state: determine dominant state from cluster nodes.
// Severity order: red > yellow > green > unknown.
export function getClusterRepresentativeState(cluster) {
  if (!cluster || !cluster.nodes || cluster.nodes.length === 0) {
    return { state: STATE.UNMONITORED, severity: SEVERITY.UNMONITORED }
  }

  // Map severity to priority (higher = more severe)
  const severityPriority = { red: 4, yellow: 3, green: 2, unknown: 1, unmonitored: 0, asleep: 1 }

  let maxSeverity = severityPriority.unmonitored
  let representativeState = { state: STATE.UNMONITORED, severity: SEVERITY.UNMONITORED }

  cluster.nodes.forEach(node => {
    const state = classifyNode(node)
    const priority = severityPriority[state.severity] || 0

    if (priority > maxSeverity) {
      maxSeverity = priority
      representativeState = state
    }
  })

  return representativeState
}

// Repeat failure group: identical consecutive failures fold into one grouped row with count.
// Direct test of "repeat failure, grouped by cause" requirement.
export function groupRepeatedFailures(nodes) {
  if (!nodes || nodes.length === 0) return []

  const grouped = []
  let current = null
  let count = 0

  nodes.forEach((node) => {
    const isRed = classifyNode(node).severity === SEVERITY.RED
    const currentIsRed = current && classifyNode(current).severity === SEVERITY.RED
    const sameCause = current && current.cause === node.cause && current.cause !== undefined && isRed && currentIsRed

    if (sameCause) {
      count++
    } else {
      if (current && count > 1) {
        grouped.push({
          ...current,
          _grouped: true,
          groupCount: count,
          state: STATE.REPEAT_FAILURE_GROUPED_BY_CAUSE,
        })
      } else if (current) {
        grouped.push(current)
      }
      current = node
      count = 1
    }
  })

  if (current && count > 1) {
    grouped.push({
      ...current,
      _grouped: true,
      groupCount: count,
      state: STATE.REPEAT_FAILURE_GROUPED_BY_CAUSE,
    })
  } else if (current) {
    grouped.push(current)
  }

  return grouped
}
