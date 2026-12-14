// Sample data for the #1655 section-motion mock-up, shaped like the Workshop Now feed (workshop_feed.js).
// No private names; all titles are public work.
(function (root) {
  'use strict'

  // A minimal Workshop Now feed shape: { prs, tickets, projects, running, queue, proposals, machines }
  // Each item in a section has { key, number, title, section, type, ... }
  const sections = {
    // 10-item simultaneous move scenario: items shifting between sections
    simultaneous: {
      prs: [
        { key: 'pr1', number: 101, title: 'Main gate: checks read their own state from Health, not main red', section: 'yours', tier: 'needs-you', type: 'pr' },
        { key: 'pr2', number: 102, title: 'marvin show: open what a session is talking about', section: 'marvin', tier: 'running', type: 'pr', liveEvent: true },
        { key: 'pr3', number: 103, title: 'Mock-up: plan usage and throttle switchwith guardrails', section: 'yours', tier: 'needs-you', type: 'pr' },
        { key: 'pr4', number: 104, title: 'Profile parity: one facts file, one check, Health row on drift', section: 'waiting', tier: 'draft', isDraft: true, type: 'pr' },
        { key: 'pr5', number: 105, title: 'Activity: helper tabs show their group colour', section: 'marvin', tier: 'running', type: 'pr', liveEvent: true }
      ],
      tickets: [
        { key: 'ti1', number: 1001, title: 'Vitals: one card per budget, soft and hard lines', section: 'next', type: 'ticket' },
        { key: 'ti2', number: 1002, title: 'Disk first aid: clear build caches before build', section: 'next', type: 'ticket' },
        { key: 'ti3', number: 1003, title: 'Ticket links: a ticket names tickets it builds on', section: 'yours', type: 'ticket' },
        { key: 'ti4', number: 1004, title: 'Topic handoffs: each by project and topic', section: 'marvin', type: 'ticket', liveEvent: true },
        { key: 'ti5', number: 1005, title: 'Live Accounts: checks, expiry warnings, renewal', section: 'waiting', type: 'ticket' }
      ],
      projects: [],
      running: [],
      queue: [],
      proposals: [],
      machines: {}
    },

    // Flip-and-back pair: an item moves twice
    flipAndBack: {
      prs: [
        { key: 'pr201', number: 201, title: 'Health checks: read their own state', section: 'yours', tier: 'needs-you', type: 'pr' },
        { key: 'pr202', number: 202, title: 'marvin show: dashboard opener', section: 'next', type: 'pr' }
      ],
      tickets: [],
      projects: [],
      running: [],
      queue: [],
      proposals: [],
      machines: {}
    },

    // Stale-data no-op pair: same section before and after
    noOp: {
      prs: [
        { key: 'pr301', number: 301, title: 'Usage chart: hourly budget line', section: 'marvin', tier: 'running', type: 'pr', liveEvent: true }
      ],
      tickets: [
        { key: 'ti301', number: 1301, title: 'Scheduler: retry policy on network', section: 'waiting', type: 'ticket' }
      ],
      projects: [],
      running: [],
      queue: [],
      proposals: [],
      machines: {}
    },

    // Collapsed-section destination: sections collapse and expand
    collapsedDestination: {
      prs: [],
      tickets: [
        { key: 'ti401', number: 1401, title: 'Accounts: verify every credential', section: 'yours', type: 'ticket' },
        { key: 'ti402', number: 1402, title: 'Email triage: folders and rules', section: 'marvin', type: 'ticket', liveEvent: true }
      ],
      projects: [
        { key: 'proj1', name: 'MARVIN', section: 'marvin', collapsed: false, items: [] },
        { key: 'proj2', name: 'Seal Speak', section: 'marvin', collapsed: false, items: [] }
      ],
      running: [],
      queue: [],
      proposals: [],
      machines: {}
    },

    // Key mid-merge: items locked during merge (excludeKeys test scenario)
    midMerge: {
      prs: [
        { key: 'pr501', number: 501, title: 'Fixed: main red, check outside state', section: 'yours', tier: 'needs-you', type: 'pr' },
        { key: 'pr502', number: 502, title: 'Vitals: disk per machine', section: 'marvin', tier: 'running', type: 'pr', liveEvent: true }
      ],
      tickets: [],
      projects: [],
      running: [],
      queue: [],
      proposals: [],
      machines: {}
    }
  }

  root.SampleData1655 = { sections }
})(typeof globalThis !== 'undefined' ? globalThis : window)
