// Sample fixtures for health graph visualization mock-up: normal state, hundreds-of-nodes,
// empty, malformed record, stale, missing-source.

export const FIXTURES = {
  // Normal state: mix of green (expected), yellow (unexpected/missed), red (failed)
  normal: {
    nodes: [
      { id: 'graphify-query', called: true, outcome: 'success', cause: null, checked_at: new Date(Date.now() - 30000).toISOString(), tolerance_ms: 300000 },
      { id: 'bash-rg', called: true, outcome: 'success', cause: null, checked_at: new Date(Date.now() - 25000).toISOString(), tolerance_ms: 300000 },
      { id: 'graphify-rebuild', called: true, outcome: 'failed', cause: 'timeout', checked_at: new Date(Date.now() - 120000).toISOString(), tolerance_ms: 300000 },
      { id: 'tool-usage-parse', called: false, trigger: 'daily-job', cause: null, checked_at: new Date(Date.now() - 50000).toISOString(), tolerance_ms: 300000 },
    ],
    edges: [],
  },

  // Hundreds of nodes: should not cluster (Direction B shows each), all in module buckets
  'hundreds-of-nodes': {
    nodes: Array.from({ length: 150 }, (_, i) => ({
      id: `node-${i}`,
      called: i % 10 !== 0,
      outcome: i % 7 === 0 ? 'failed' : 'success',
      cause: ['timeout', 'network', 'memory'][i % 3],
      checked_at: new Date(Date.now() - Math.random() * 300000).toISOString(),
      tolerance_ms: 300000,
    })),
    edges: [],
  },

  // Empty: zero nodes/edges
  empty: {
    nodes: [],
    edges: [],
  },

  // Malformed record: missing cause, timestamp, trigger, etc.
  'malformed-record': {
    nodes: [
      { id: 'incomplete-1' },
      { id: 'incomplete-2', called: true },
      { id: 'incomplete-3', called: false }, // missing trigger
      { id: 'incomplete-4', called: true, outcome: 'success', cause: null },
    ],
    edges: [],
  },

  // Stale: nodes older than their tolerance
  stale: {
    nodes: [
      { id: 'old-graphify', called: true, outcome: 'success', checked_at: new Date(Date.now() - 500000).toISOString(), tolerance_ms: 300000 },
      { id: 'old-bash', called: true, outcome: 'success', checked_at: new Date(Date.now() - 400000).toISOString(), tolerance_ms: 300000 },
      { id: 'recent-rg', called: true, outcome: 'success', checked_at: new Date(Date.now() - 30000).toISOString(), tolerance_ms: 300000 },
    ],
    edges: [],
  },

  // Missing source: no data files referenced (simulates incomplete setup)
  'missing-source': {
    nodes: [
      { id: 'node-1', called: true, outcome: 'success' },
      { id: 'node-2', called: true, outcome: 'success' },
    ],
    edges: [],
    _note: 'No checked_at or tolerance_ms: sources are missing',
  },

}
