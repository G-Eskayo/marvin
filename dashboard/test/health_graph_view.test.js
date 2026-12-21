import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import { execFileSync } from 'child_process'
import path from 'path'
import { fileURLToPath } from 'url'
import {
  classifyNode,
  source,
  getDrilldownLevel,
  desaturateForStaleness,
  isNarrowWidth,
  validateNode,
  getEmptyState,
  detailNode,
  failingStep,
  groupByModule,
  timelineBySeverity,
  moduleCountsLine,
  failuresByCause,
  sayAgo,
  when,
  STATE,
  SEVERITY,
  STATE_STYLE,
  STATE_GROUP_ORDER,
  STATE_GROUP_LABEL,
} from '../../docs/design/714-health-graph/health_graph_view.js'
import { FIXTURES, NOW } from '../../docs/design/714-health-graph/sample_data.js'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const MOCK = path.join(ROOT, 'docs', 'design', '714-health-graph')

describe('health_graph_view', () => {
  // Test 1: Module sorting by tier (Failed > Needs look > Fine > Stale) → newest in top tier → name
  describe('direction B: a tree by module with tier-based sorting', () => {
    it('a module with a failure sorts above a module with none, even when the clean module is newer', () => {
      const now = Date.now()
      const nodes = [
        { id: 'zebra-ok', called: true, outcome: 'success', checked_at: new Date(now - 1000).toISOString(), tolerance_ms: 300000 },
        { id: 'alpha-fail', called: true, outcome: 'failed', checked_at: new Date(now - 100000).toISOString(), tolerance_ms: 300000 },
      ]
      const result = groupByModule(nodes, now)
      expect(result.length).toBe(2)
      // Find which module comes first
      const failMod = result.find(m => m.module === 'alpha')
      const okMod = result.find(m => m.module === 'zebra')
      // Red-tier module (alpha-fail) should come before green-tier module
      expect(failMod.groups[0].severity).toBe('red')
      expect(okMod.groups[0].severity).toBe('green')
      expect(result.indexOf(failMod)).toBeLessThan(result.indexOf(okMod))
    })

    it('within the same tier, the module with the more recent event in that tier sorts first', () => {
      const nodes = [
        { id: 'bash-fail-1', called: true, outcome: 'failed', checked_at: new Date(Date.now() - 50000).toISOString(), tolerance_ms: 300000 },
        { id: 'task-fail', called: true, outcome: 'failed', checked_at: new Date(Date.now() - 100000).toISOString(), tolerance_ms: 300000 },
      ]
      const result = groupByModule(nodes)
      expect(result.length).toBe(2)
      expect(result[0].module).toBe('bash')
      expect(result[0].groups[0].severity).toBe('red')
      expect(result[1].module).toBe('task')
      expect(result[1].groups[0].severity).toBe('red')
    })

    it('ties at identical timestamps break by module name, stable regardless of input order', () => {
      const timestamp = new Date(Date.now() - 50000).toISOString()
      const nodes1 = [
        { id: 'task-fail', called: true, outcome: 'failed', checked_at: timestamp, tolerance_ms: 300000 },
        { id: 'bash-fail', called: true, outcome: 'failed', checked_at: timestamp, tolerance_ms: 300000 },
      ]
      const nodes2 = [
        { id: 'bash-fail', called: true, outcome: 'failed', checked_at: timestamp, tolerance_ms: 300000 },
        { id: 'task-fail', called: true, outcome: 'failed', checked_at: timestamp, tolerance_ms: 300000 },
      ]
      const result1 = groupByModule(nodes1).map(m => m.module)
      const result2 = groupByModule(nodes2).map(m => m.module)
      expect(result1).toEqual(result2)
      expect(result1).toEqual(['bash', 'task'])
      expect(groupByModule(nodes1)[0].groups[0].severity).toBe('red')
      expect(groupByModule(nodes2)[0].groups[0].severity).toBe('red')
    })

    it('a module whose checks are all stale sits in the last group, even with other modules present', () => {
      const now = Date.now()
      const nodes = [
        { id: 'bash-ok', called: true, outcome: 'success', checked_at: new Date(now - 10000).toISOString(), tolerance_ms: 100000 },
        { id: 'stale-query', called: true, outcome: 'success', checked_at: new Date(now - 200000).toISOString(), tolerance_ms: 100000 },
      ]
      const result = groupByModule(nodes, now)
      const staleIdx = result.findIndex(m => m.module === 'stale')
      const bashIdx = result.findIndex(m => m.module === 'bash')
      expect(staleIdx).toBeGreaterThan(bashIdx)
    })

    it('full tier order end-to-end: four modules one per tier (Failed, Needs a look, Fine, Stale)', () => {
      const now = Date.now()
      const nodes = [
        { id: 'failed-node', called: true, outcome: 'failed', checked_at: new Date(now - 10000).toISOString(), tolerance_ms: 100000 },
        { id: 'needs-call', called: false, trigger: 'event', checked_at: new Date(now - 10000).toISOString(), tolerance_ms: 100000 },
        { id: 'green-ok', called: true, outcome: 'success', checked_at: new Date(now - 10000).toISOString(), tolerance_ms: 100000 },
        { id: 'stale-data', called: true, outcome: 'success', checked_at: new Date(now - 200000).toISOString(), tolerance_ms: 100000 },
      ]
      const result = groupByModule(nodes, now)
      const tiers = result.map(m => m.groups[0]?.severity || 'other')
      expect(tiers).toEqual(['red', 'yellow', 'green', 'other'])
    })

    it("an open module's own checks come back pre-grouped with all tiers represented", () => {
      const now = Date.now()
      const nodes = [
        { id: 'check-fail', called: true, outcome: 'failed', checked_at: new Date(now - 30000).toISOString(), tolerance_ms: 300000 },
        { id: 'check-ok', called: true, outcome: 'success', checked_at: new Date(now - 10000).toISOString(), tolerance_ms: 300000 },
      ]
      const result = groupByModule(nodes, now)
      expect(result.length).toBe(1)
      const module = result[0]
      expect(module.module).toBe('check')
      expect(module.groups.length).toBeGreaterThan(0)
      // Should have both red and green groups
      const severities = module.groups.map(g => g.severity)
      expect(severities).toContain('red')
      expect(severities).toContain('green')
      // Red should come before green
      expect(severities.indexOf('red')).toBeLessThan(severities.indexOf('green'))
    })

    it('malformed node (no id, no checked_at) lands in the (no id) module without throwing', () => {
      const nodes = [
        { called: true, outcome: 'success' },
      ]
      expect(() => groupByModule(nodes)).not.toThrow()
      const result = groupByModule(nodes)
      expect(result.length).toBeGreaterThan(0)
      expect(result.some(m => m.module === '(no id)')).toBe(true)
    })

    it('groupByModule(null) and groupByModule(undefined) return []', () => {
      expect(groupByModule(null)).toEqual([])
      expect(groupByModule(undefined)).toEqual([])
    })

    it('groupByModule([]) returns []', () => {
      expect(groupByModule([])).toEqual([])
    })

    it('hundreds-of-nodes: every node accounted for, none dropped or duplicated', () => {
      const nodes = FIXTURES['hundreds-of-nodes'].nodes
      const result = groupByModule(nodes, NOW)

      // Collect all node IDs and count total nodes
      const foundNodeIds = new Set()
      let totalNodeCount = 0
      for (const module of result) {
        for (const group of module.groups) {
          for (const node of group.nodes) {
            foundNodeIds.add(node.id)
            totalNodeCount++
          }
        }
      }

      // Check total count matches (catches duplicates and missing)
      expect(totalNodeCount).toBe(nodes.length)

      // Check all input nodes are found and no duplicates
      expect(foundNodeIds.size).toBe(nodes.length)

      // Check all input nodes are found
      for (const node of nodes) {
        expect(foundNodeIds.has(node.id)).toBe(true)
      }

      // A busy day is only a test of the layout if it's spread out and mixed.
      expect(nodes.length).toBe(150)
      expect(result.length).toBe(14)
      expect(new Set(result.map((m) => m.groups[0].severity))).toEqual(new Set(['red', 'yellow', 'green', 'other']))
    })

    it('an unreadable date never upsets the order or passes for fresh', () => {
      const nodes = ['not a date', new Date(NOW - 1000).toISOString(), null, new Date(NOW - 5000).toISOString()]
        .map((checked_at, i) => ({ id: `m-${i}`, called: true, outcome: 'success', checked_at }))
      expect(timelineBySeverity(nodes, NOW)[0].nodes.map((n) => n.id)).toEqual(['m-1', 'm-3', 'm-0', 'm-2'])
      expect(when({ checked_at: 'not a date' })).toBe(-Infinity)
      expect(classifyNode({ ...nodes[0], tolerance_ms: 1000 }, NOW).state).toBe(STATE.STALE)
    })
  })

  describe('repeat failures and times, in words', () => {
    it('the same cause is one line with a count, most often first', () => {
      const rebuild = FIXTURES.normal.nodes.find((n) => n.id === 'graph-rebuild')
      expect(failuresByCause(rebuild.runs).map((c) => [c.cause, c.times])).toEqual([['Ran out of time', 3], ['Disk was full', 1]])
      expect(failuresByCause([{ result: 'failed' }, null, { result: 'success' }])).toEqual([{ cause: 'Unknown reason', step: null, times: 1, last: null }])
      expect(failuresByCause(null)).toEqual([])
    })

    it.each([[0, 'just now'], [1, '1 minute ago'], [59, '59 minutes ago'], [60, '1 hour ago'], [2880, '2 days ago'], [-5, 'just now']])('%i minutes is "%s"', (m, want) => {
      expect(sayAgo(new Date(NOW - m * 60000).toISOString(), NOW)).toBe(want)
    })

    it('no date is "never"', () => expect([sayAgo(null, NOW), sayAgo('x', NOW)]).toEqual(['never', 'never']))
  })

  describe('the page', () => {
    const page = readFileSync(path.join(MOCK, 'index.html'), 'utf8')
    it('has no script in its markup, so nothing in the address can run', () => expect(page).not.toMatch(/\son[a-z]+=/i))
    it('shows no file paths or notes for developers', () => expect(page.split('<body>')[1]).not.toMatch(/~\/|\.py|\.db|fixture state|Resize|Fixture:/))
  })

  // Test 11-14: Module counts line
  describe('module counts line', () => {
    it('three non-zero groups render as "2 failed · 1 needs a look · 14 fine"', () => {
      const groups = [
        { severity: 'red', nodes: Array(2).fill(null).map((_, i) => ({ id: `r${i}` })) },
        { severity: 'yellow', nodes: Array(1).fill(null).map((_, i) => ({ id: `y${i}` })) },
        { severity: 'green', nodes: Array(14).fill(null).map((_, i) => ({ id: `g${i}` })) },
      ]
      const line = moduleCountsLine(groups)
      expect(line).toBe('2 failed · 1 needs a look · 14 fine')
    })

    it('two or more "need" a look', () => {
      expect(moduleCountsLine([{ severity: 'yellow', nodes: [{ id: 'a' }, { id: 'b' }] }])).toBe('2 need a look')
    })

    it('a group with zero failures never includes the word "failed"', () => {
      const groups = [
        { severity: 'red', nodes: [] },
        { severity: 'yellow', nodes: [{ id: 'y1' }] },
        { severity: 'green', nodes: [{ id: 'g1' }] },
      ]
      const line = moduleCountsLine(groups)
      expect(line).not.toContain('0 failed')
      expect(line).toContain('needs a look')
    })

    it('empty/undefined groups input returns the named empty state message', () => {
      expect(moduleCountsLine([])).toBe(getEmptyState().message)
      expect(moduleCountsLine(null)).toBe(getEmptyState().message)
      expect(moduleCountsLine(undefined)).toBe(getEmptyState().message)
    })

    it('a group with empty nodes array is skipped, never rendered as "0 x"', () => {
      const groups = [
        { severity: 'red', nodes: [] },
        { severity: 'yellow', nodes: [] },
        { severity: 'green', nodes: [{ id: 'g1' }] },
      ]
      const line = moduleCountsLine(groups)
      expect(line).not.toContain('0 ')
      expect(line).toBe('1 fine')
    })
  })

  // Test 15-17: No A or C layout code remains
  describe('no A or C layout code remains', () => {
    it('clusterNodes, rollupAllRed, getClusterRepresentativeState, groupRepeatedFailures, clusterSummary, DIRECTIONS are not exported', () => {
      const src = readFileSync(path.join(MOCK, 'health_graph_view.js'), 'utf8')
      expect(src).not.toMatch(/export\s+(function|const)\s+(clusterNodes|rollupAllRed|getClusterRepresentativeState|groupRepeatedFailures|clusterSummary|DIRECTIONS)\b/)
    })

    it('index.html contains no direction=, renderAllStates, renderClusteredView, renderTimeline, or DIRECTIONS references', () => {
      const src = readFileSync(path.join(MOCK, 'index.html'), 'utf8')
      expect(src).not.toMatch(/direction\s*=\s*['"]/)
      expect(src).not.toMatch(/\brenderAllStates\b/)
      expect(src).not.toMatch(/\brenderClusteredView\b/)
      expect(src).not.toMatch(/\brenderTimeline\b/)
      expect(src).not.toMatch(/\bDIRECTIONS\b/)
    })

    it("sample_data.js's FIXTURES no longer has all-red, narrow-boundary, or repeat-failures keys", () => {
      const src = readFileSync(path.join(MOCK, 'sample_data.js'), 'utf8')
      expect(src).not.toMatch(/'all-red'\s*:/)
      expect(src).not.toMatch(/'narrow-boundary'\s*:/)
      expect(src).not.toMatch(/'repeat-failures'\s*:/)
    })
  })

  // Existing tests kept as-is (untouched logic)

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

  describe('colour-blind safety', () => {
    it('every state has unique (shape, icon) pair independent of colour', () => {
      const pairs = new Set()
      Object.values(STATE_STYLE).forEach(style => {
        const pair = `${style.shape}:${style.icon}`
        expect(pairs.has(pair), `Duplicate shape:icon pair: ${pair}`).toBe(false)
        pairs.add(pair)
      })
      expect(pairs.size).toBe(Object.keys(STATE_STYLE).length)
    })
  })

  describe('empty state', () => {
    it('renders named empty state for zero nodes', () => {
      const state = getEmptyState()
      expect(state._isEmpty).toBe(true)
      expect(state.message).toBeTruthy()
      expect(state.detail).toBeTruthy()
    })
  })

  describe('malformed records fallback', () => {
    it('handles missing cause, timestamp, trigger without throwing', () => {
      const node = { called: true }
      const validated = validateNode(node)
      expect(validated.cause).toBe('unknown')
      expect(validated.timestamp).toBeNull()
      expect(validated.trigger).toBeNull()
    })

    it('classifies node with missing fields', () => {
      const node = {}
      const classified = classifyNode(node)
      expect(classified.state).toBe(STATE.UNMONITORED)
      expect(classified.severity).toBe(SEVERITY.UNMONITORED)
    })
  })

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

  describe('staleness gradient', () => {
    it('desaturates stale nodes per staleness gradient rule', () => {
      const now = Date.now()
      const node = {
        checked_at: new Date(now - 105000).toISOString(),
        tolerance_ms: 100000,
      }
      const opacity = desaturateForStaleness(node, now)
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
      expect(slightlyStaleOpacity).toBeGreaterThan(veryStaleOpacity)
      expect(veryStaleOpacity).toBeCloseTo(0.2, 1)
      expect(slightlyStaleOpacity).toBeGreaterThan(0.95)
    })
  })

  describe('narrow width handling', () => {
    it('flags width < 900px as narrow', () => {
      expect(isNarrowWidth(400)).toBe(true)
      expect(isNarrowWidth(899)).toBe(true)
      expect(isNarrowWidth(900)).toBe(false)
      expect(isNarrowWidth(1000)).toBe(false)
    })
  })

  describe('scope boundary', () => {
    it('concurrency and permissions are out of scope: the mock-up does no I/O and production code never loads it', () => {
      for (const f of ['health_graph_view.js', 'sample_data.js']) {
        const src = readFileSync(path.join(MOCK, f), 'utf8')
        expect(src, f).not.toMatch(/\bfetch\(|XMLHttpRequest|localStorage|indexedDB|require\(|from ['"](fs|path|os|child_process)['"]|process\./)
        for (const [, spec] of src.matchAll(/^import .* from ['"]([^'"]+)['"]/gm)) expect(spec.startsWith('./'), `${f} imports ${spec}`).toBe(true)
      }
      let users = ''
      try {
        users = execFileSync('git', ['grep', '-l', '714-health-graph', '--', 'dashboard/src', 'dashboard/electron', 'lib'], { cwd: ROOT, encoding: 'utf8' }).trim()
      } catch (e) {
        if (e.status !== 1) throw e
      }
      expect(users).toBe('')
    })
  })

  describe('drill-down levels', () => {
    it('provides whole-graph level 0', () => {
      const level = getDrilldownLevel(0)
      expect(level.name).toBe('whole-graph')
    })

    it('provides module-tree level 1', () => {
      const level = getDrilldownLevel(1)
      expect(level.name).toBe('module-tree')
    })

    it('provides check-history level 2', () => {
      const level = getDrilldownLevel(2)
      expect(level.name).toBe('check-history')
    })

    it('provides failing-step level 3', () => {
      const level = getDrilldownLevel(3)
      expect(level.name).toBe('failing-step')
    })
  })

  describe('timeline by severity', () => {
    it('groups and sorts by severity (red first, then yellow, green, other), newest first within each', () => {
      const nodes = [
        { id: 'n1', called: true, outcome: 'success', checked_at: new Date(Date.now() - 50000).toISOString() },
        { id: 'n2', called: true, outcome: 'failed', checked_at: new Date(Date.now() - 10000).toISOString() },
        { id: 'n3', called: false, trigger: 'event', checked_at: new Date(Date.now() - 30000).toISOString() },
      ]
      const result = timelineBySeverity(nodes)
      expect(result[0].severity).toBe('red')
      expect(result[0].nodes[0].id).toBe('n2')
      expect(result[1].severity).toBe('yellow')
    })
  })

  describe('state group constants', () => {
    it('STATE_GROUP_ORDER and STATE_GROUP_LABEL are defined and consistent', () => {
      expect(STATE_GROUP_ORDER).toEqual(['red', 'yellow', 'green', 'other'])
      expect(Object.keys(STATE_GROUP_LABEL)).toEqual(STATE_GROUP_ORDER)
    })
  })
})
