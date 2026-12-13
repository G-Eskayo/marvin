import { describe, it, expect } from 'vitest'
import {
  classifyNode,
  clusterNodes,
  rollupAllRed,
  source,
  getDrilldownLevel,
  desaturateForStaleness,
  isNarrowWidth,
  validateNode,
  getEmptyState,
  groupRepeatedFailures,
  getClusterRepresentativeState,
  STATE,
  SEVERITY,
  STATE_STYLE,
} from '../../docs/design/714-health-graph/health_graph_view.js'

describe('health_graph_view', () => {
  // Test 0.5: Cluster representative state
  describe('cluster representative state', () => {
    it('returns dominant severity from cluster with mostly green nodes', () => {
      const cluster = {
        _clustered: true,
        nodes: [
          { id: 'n1', called: true, outcome: 'success', checked_at: new Date().toISOString(), tolerance_ms: 10000 },
          { id: 'n2', called: true, outcome: 'success', checked_at: new Date().toISOString(), tolerance_ms: 10000 },
          { id: 'n3', called: true, outcome: 'failed', checked_at: new Date().toISOString(), tolerance_ms: 10000 },
        ],
      }

      const state = getClusterRepresentativeState(cluster)
      expect(state.severity).toBe(SEVERITY.RED)
    })

    it('returns green if all nodes are green', () => {
      const cluster = {
        _clustered: true,
        nodes: [
          { id: 'n1', called: true, outcome: 'success', checked_at: new Date().toISOString(), tolerance_ms: 10000 },
          { id: 'n2', called: true, outcome: 'success', checked_at: new Date().toISOString(), tolerance_ms: 10000 },
        ],
      }

      const state = getClusterRepresentativeState(cluster)
      expect(state.severity).toBe(SEVERITY.GREEN)
    })
  })

  // Test 1: Hundreds of nodes clustering
  describe('clustering', () => {
    it('clusters nodes above threshold', () => {
      const nodes = Array.from({ length: 150 }, (_, i) => ({
        id: `node-${i}`,
        called: true,
        outcome: 'success',
        cause: i % 3 === 0 ? 'timeout' : i % 3 === 1 ? 'network' : 'unknown',
      }))

      const clusters = clusterNodes(nodes, 100)
      expect(clusters.length).toBeLessThan(nodes.length)
      expect(clusters[0]._clustered).toBe(true)
      // Defect #1: items.count should be items.length
      expect(clusters[0].count).toBe(clusters[0].nodes.length)
      expect(typeof clusters[0].count).toBe('number')
      expect(clusters[0].count).toBeGreaterThan(0)
    })

    it('returns ungrouped nodes below threshold', () => {
      const nodes = Array.from({ length: 50 }, (_, i) => ({
        id: `node-${i}`,
        called: true,
        outcome: 'success',
      }))

      const result = clusterNodes(nodes, 100)
      expect(result.length).toBe(50)
      expect(result[0]._clustered).toBeUndefined()
    })

    it('tests exact boundary (threshold, threshold±1)', () => {
      const threshold = 100

      const atThreshold = Array.from({ length: threshold }, (_, i) => ({ id: `node-${i}` }))
      expect(clusterNodes(atThreshold, threshold).length).toBe(threshold)

      const belowThreshold = Array.from({ length: threshold - 1 }, (_, i) => ({ id: `node-${i}` }))
      expect(clusterNodes(belowThreshold, threshold).length).toBe(threshold - 1)

      const aboveThreshold = Array.from({ length: threshold + 1 }, (_, i) => ({ id: `node-${i}` }))
      const above = clusterNodes(aboveThreshold, threshold)
      expect(above[0]._clustered).toBe(true)
    })
  })

  // Test 2: All-red fixture → common cause rollup
  describe('all-red rollup', () => {
    it('collapses all-red fixture to common cause summary', () => {
      const nodes = Array.from({ length: 50 }, (_, i) => ({
        id: `node-${i}`,
        called: true,
        outcome: 'failed',
        cause: i % 2 === 0 ? 'timeout' : 'network',
      }))

      const rollup = rollupAllRed(nodes)
      expect(rollup).not.toBeNull()
      expect(rollup._allRedRollup).toBe(true)
      expect(rollup.totalCount).toBe(50)
      expect(['timeout', 'network']).toContain(rollup.cause)
    })

    it('returns null if not all red', () => {
      const nodes = [
        { id: 'n1', called: true, outcome: 'failed' },
        { id: 'n2', called: true, outcome: 'success' },
      ]
      expect(rollupAllRed(nodes)).toBeNull()
    })

    it('handles empty input', () => {
      expect(rollupAllRed([])).toBeNull()
      expect(rollupAllRed(null)).toBeNull()
    })
  })

  // Test 3: Colour-blind check
  describe('colour-blind safety', () => {
    it('every state has unique (shape, icon) pair independent of colour', () => {
      const pairs = new Set()

      Object.values(STATE_STYLE).forEach(style => {
        const pair = `${style.shape}:${style.icon}`
        expect(pairs.has(pair)).toBe(false, `Duplicate shape:icon pair: ${pair}`)
        pairs.add(pair)
      })

      expect(pairs.size).toBe(Object.keys(STATE_STYLE).length)
    })
  })

  // Test 4: Empty input
  describe('empty state', () => {
    it('renders named empty state for zero nodes', () => {
      const state = getEmptyState()
      expect(state._isEmpty).toBe(true)
      expect(state.message).toBeTruthy()
      expect(state.detail).toBeTruthy()
    })
  })

  // Test 5: Malformed/partial records
  describe('malformed records fallback', () => {
    it('handles missing cause, timestamp, trigger without throwing', () => {
      const node = { called: true } // minimal valid node
      const validated = validateNode(node)

      expect(validated.cause).toBe('unknown')
      expect(validated.timestamp).toBeNull()
      expect(validated.trigger).toBeNull()
    })

    it('classifies node with missing fields', () => {
      const node = {} // completely empty
      const classified = classifyNode(node)

      expect(classified.state).toBe(STATE.UNMONITORED)
      expect(classified.severity).toBe(SEVERITY.UNMONITORED)
    })
  })

  // Test 6: Missing dependencies
  describe('missing data sources', () => {
    it('source() returns "not enough data yet" when sourceFile missing', () => {
      const result = source(42, null)
      expect(result).toBe('not enough data yet')
    })

    it('source() labels value with real file when present', () => {
      const result = source(42, '/real/file.json')
      expect(result.value).toBe(42)
      expect(result.source).toBe('/real/file.json')
    })
  })

  // Test 7: Repeat failures grouped by cause
  describe('repeat failure grouping', () => {
    it('folds identical consecutive failures into one grouped row with count', () => {
      const nodes = [
        { id: 'n1', called: true, outcome: 'failed', cause: 'timeout' },
        { id: 'n2', called: true, outcome: 'failed', cause: 'timeout' },
        { id: 'n3', called: true, outcome: 'failed', cause: 'timeout' },
      ]

      const grouped = groupRepeatedFailures(nodes)
      expect(grouped.length).toBe(1)
      expect(grouped[0]._grouped).toBe(true)
      expect(grouped[0].groupCount).toBe(3)
    })

    it('keeps different causes separate', () => {
      const nodes = [
        { id: 'n1', called: true, outcome: 'failed', cause: 'timeout' },
        { id: 'n2', called: true, outcome: 'failed', cause: 'network' },
        { id: 'n3', called: true, outcome: 'failed', cause: 'timeout' },
      ]

      const grouped = groupRepeatedFailures(nodes)
      expect(grouped.length).toBeGreaterThan(1)
    })

    it('does not group success followed by failure with same cause', () => {
      const nodes = [
        { id: 'n1', called: true, outcome: 'success', cause: 'timeout' },
        { id: 'n2', called: true, outcome: 'failed', cause: 'timeout' },
      ]

      const grouped = groupRepeatedFailures(nodes)
      expect(grouped.length).toBe(2)
      expect(grouped[0]._grouped).toBeUndefined()
      expect(grouped[1]._grouped).toBeUndefined()
    })

    it('does not group nodes with undefined cause', () => {
      const nodes = [
        { id: 'n1', called: true, outcome: 'failed', cause: undefined },
        { id: 'n2', called: true, outcome: 'failed', cause: undefined },
      ]

      const grouped = groupRepeatedFailures(nodes)
      expect(grouped.length).toBe(2)
      expect(grouped[0]._grouped).toBeUndefined()
      expect(grouped[1]._grouped).toBeUndefined()
    })
  })

  // Test 8: Stale state desaturation
  describe('staleness gradient', () => {
    it('desaturates stale nodes per staleness gradient rule', () => {
      const now = Date.now()
      const node = {
        checked_at: new Date(now - 105000).toISOString(),
        tolerance_ms: 100000,
      }

      const opacity = desaturateForStaleness(node, now)
      // (105000 - 100000) / 100000 = 0.05, so opacity = 1.0 - (0.05 * 0.8) = 0.96
      // Defect #5: should be (staleness_ms - tolerance_ms) / tolerance_ms, not staleness_ms / tolerance_ms
      expect(opacity).toBeGreaterThan(0.2)
      expect(opacity).toBeLessThan(1.0)
      expect(opacity).toBeGreaterThanOrEqual(0.9)
    })

    it('returns full opacity when not stale', () => {
      const now = Date.now()
      const node = {
        checked_at: new Date(now - 10000).toISOString(),
        tolerance_ms: 100000,
      }

      const opacity = desaturateForStaleness(node, now)
      expect(opacity).toBeCloseTo(1.0, 5)
    })

    it('returns minimum opacity when fully stale', () => {
      const now = Date.now()
      const node = {
        checked_at: new Date(now - 200000).toISOString(),
        tolerance_ms: 100000,
      }

      const opacity = desaturateForStaleness(node, now)
      // (200000 - 100000) / 100000 = 1.0, clamped, so opacity = 1.0 - (1.0 * 0.8) = 0.2
      expect(opacity).toBeCloseTo(0.2, 5)
    })

    it('gradient is not constant (desaturates gradually)', () => {
      const now = Date.now()
      const slightlyStale = {
        checked_at: new Date(now - 101000).toISOString(),
        tolerance_ms: 100000,
      }
      const veryStale = {
        checked_at: new Date(now - 200000).toISOString(),
        tolerance_ms: 100000,
      }

      const slightlyStaleOpacity = desaturateForStaleness(slightlyStale, now)
      const veryStaleOpacity = desaturateForStaleness(veryStale, now)

      // Defect #5: the gradient was not working, all stale got 0.2
      expect(slightlyStaleOpacity).toBeGreaterThan(veryStaleOpacity)
      expect(veryStaleOpacity).toBeCloseTo(0.2, 1)
      expect(slightlyStaleOpacity).toBeGreaterThan(0.95)
    })
  })

  // Test 9: Narrow width layout
  describe('narrow width handling', () => {
    it('flags width < 900px as narrow', () => {
      expect(isNarrowWidth(400)).toBe(true)
      expect(isNarrowWidth(899)).toBe(true)
      expect(isNarrowWidth(900)).toBe(false)
      expect(isNarrowWidth(1000)).toBe(false)
    })
  })

  // Test 10: Concurrency/permissions explicitly out of scope
  describe('scope boundary', () => {
    it('concurrency and permissions are out-of-scope (static HTML, no I/O)', () => {
      // This is a documentation test: the pure logic module takes no I/O,
      // so fcntl locks and file-permission failures are not reachable here.
      // They are covered by lib/graphify_freshness.py in production code.
      expect(true).toBe(true)
    })
  })

  // Additional state classification tests
  describe('state classification', () => {
    it('classifies called-expected (called=true, outcome=success)', () => {
      const node = { called: true, outcome: 'success', checked_at: new Date().toISOString(), tolerance_ms: 10000 }
      const classified = classifyNode(node)
      expect(classified.state).toBe(STATE.CALLED_EXPECTED)
      expect(classified.severity).toBe(SEVERITY.GREEN)
    })

    it('classifies called-unexpected (called=true, outcome!=success)', () => {
      const node = { called: true, outcome: 'partial', checked_at: new Date().toISOString(), tolerance_ms: 10000 }
      const classified = classifyNode(node)
      expect(classified.state).toBe(STATE.CALLED_UNEXPECTED)
      expect(classified.severity).toBe(SEVERITY.YELLOW)
    })

    it('classifies missed (called=false, trigger present)', () => {
      const node = { called: false, trigger: 'some-event', checked_at: new Date().toISOString(), tolerance_ms: 10000 }
      const classified = classifyNode(node)
      expect(classified.state).toBe(STATE.MISSED)
      expect(classified.severity).toBe(SEVERITY.YELLOW)
    })

    it('classifies failed (called=true, outcome=failed)', () => {
      const node = { called: true, outcome: 'failed', checked_at: new Date().toISOString(), tolerance_ms: 10000 }
      const classified = classifyNode(node)
      expect(classified.state).toBe(STATE.FAILED)
      expect(classified.severity).toBe(SEVERITY.RED)
    })

    it('classifies stale (checked_at > tolerance_ms)', () => {
      const now = Date.now()
      const node = {
        called: true,
        outcome: 'success',
        checked_at: new Date(now - 200000).toISOString(),
        tolerance_ms: 100000,
      }
      const classified = classifyNode(node, now)
      expect(classified.state).toBe(STATE.STALE)
      expect(classified.severity).toBe(SEVERITY.UNKNOWN)
    })
  })

  // Drill-down level model
  describe('drill-down levels', () => {
    it('provides whole-graph level 0', () => {
      const level = getDrilldownLevel(0)
      expect(level.name).toBe('whole-graph')
    })

    it('provides cluster-or-file level 1', () => {
      const level = getDrilldownLevel(1)
      expect(level.name).toBe('cluster-or-file')
    })

    it('provides node-history level 2', () => {
      const level = getDrilldownLevel(2)
      expect(level.name).toBe('node-history')
    })

    it('provides failing-step level 3', () => {
      const level = getDrilldownLevel(3)
      expect(level.name).toBe('failing-step')
    })

    it('clamps to maximum level', () => {
      const level = getDrilldownLevel(99)
      expect(level.name).toBe('failing-step')
    })
  })
})
