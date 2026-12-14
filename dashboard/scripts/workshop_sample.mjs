// Sample data for the Workshop tab's Now view (marvin#1729): one of everything the view sorts, on a fixed clock, with
// made-up tickets and PRs in a made-up repo. Used by scripts/workshop_evidence.mjs for PR screenshots and by
// test/workshop_evidence.test.jsx, which checks every section still renders from it. Never real data.
export const SAMPLE_NOW = Date.parse('2026-12-12T17:00:00Z')
export const SAMPLE_REPO = 'example/app'

const ago = (min) => new Date(SAMPLE_NOW - min * 60_000).toISOString()
const url = (n) => `https://github.com/${SAMPLE_REPO}/pull/${n}`
const pr = (number, title, extra = {}) => ({ number, title, url: url(number), repo: SAMPLE_REPO, key: `${SAMPLE_REPO}#${number}`,
  createdAt: ago(90), checks: { state: 'passing', failing: [], pending: [] }, decisions: { pending: [], problems: [] }, ticketRef: null,
  mergeQueue: null, ...extra })
const ticket = (number, title, labels = [], extra = {}) => ({ repo: SAMPLE_REPO, number, title, labels, createdAt: ago(240), updatedAt: ago(8),
  column: 'backlog', reason: '', prs: [], ...(labels.includes('needs-info') ? { decisions: { pending: ['q1'] } } : {}), ...extra })

export function sampleSource() {
  const tickets = [
    ticket(101, 'Pick the colour for the new status chip', ['needs-info', 'priority:p2']),
    ticket(102, 'Renew the signing certificate', ['ready-for-human', 'priority:p1']),
    ticket(103, 'Retry uploads that fail on a flaky network', ['ready-for-agent', 'priority:p1'], { column: 'ready' }),
    ticket(104, 'Show upload sizes in the file list', ['ready-for-agent'], { column: 'ready' }),
    ticket(105, 'Search the settings page', ['claimed:builder-1'], { column: 'progress' }),
    ticket(106, 'Export the activity log as CSV', ['claimed:builder-1'], { column: 'blocked', reason: 'Claimed by builder-1 but no activity for 3 days' }),
    ticket(107, 'Faster cold start', [], { column: 'blocked', reason: 'Pipeline failed at executing: tests timed out' }),
    ticket(108, 'Dark mode for the print view', ['hold'], { reason: 'On hold' }),
    ticket(109, 'Keyboard shortcuts help', [], { column: 'blocked', reason: 'Blocked by #101, still open' }),
    ticket(110, 'Odd spacing in the footer', ['needs-triage']),
    ticket(111, 'Undo for deleted notes', ['priority:p2'], { column: 'review', reason: 'PR #150 open', prs: [150] })
  ]
  const prs = [
    pr(150, 'Undo for deleted notes (#111)', { ticketRef: 111 }),
    pr(152, 'Sync conflicts: choose a side per field', { decisions: { pending: ['a', 'b'], problems: [] } }),
    pr(153, 'Thumbnail cache survives a restart', { checks: { state: 'pending', failing: [], pending: ['ci'], runs: [{ state: 'success' }, { state: 'pending' }] } }),
    pr(154, 'Rename projects from the sidebar', { mergeQueue: { queued: true, state: 'queued', reason: '2nd in the queue' } }),
    pr(155, 'Larger touch targets on the toolbar', { conflicts: true, mergeQueue: { reason: 'conflicts with main · needs a rebuild', conflict: true } }),
    pr(157, 'New empty-state illustration', { mockups: [{}] })
  ]
  const running = [{ repo: SAMPLE_REPO, number: 105, title: 'Search the settings page', machine: 'builder-1' }]
  const queue = [{ position: 1, repo: SAMPLE_REPO, number: 103, title: 'Retry uploads that fail on a flaky network', priority: 'p1' },
    { position: 2, repo: SAMPLE_REPO, number: 104, title: 'Show upload sizes in the file list' }]
  const proposals = [{ id: 'p-1', title: 'Weekly summary email', added: '2026-12-10' }]
  const events = new Map([[`${SAMPLE_REPO}#105`, [{ stage: 'claimed', status: 'running', timestamp: ago(18) },
    { stage: 'executing', status: 'running', timestamp: ago(3) }]]])
  return { prs, tickets, projects: [{ id: 'app', repo: SAMPLE_REPO }], running, queue, proposals, events }
}

// The feed WorkshopNow takes: the sample sorted by `buildNow`, plus whatever the scenario adds (banners' data in
// `value`, a stale `failed` list, ...).
export function sampleFeed(buildNow, extra = {}, patch = {}) {
  return { now: buildNow(patched(sampleSource(), patch), SAMPLE_NOW), failed: [], loaded: true, at: SAMPLE_NOW, ...(extra || {}) }
}

// A scenario's changes to sample items, by number: {"prs": {"150": {...}}, "tickets": {"101": {...}}}. A number the
// sample doesn't have is an error, so a scenario can't silently show nothing.
export function patched(src, patch = {}) {
  const out = { ...src }
  for (const kind of ['prs', 'tickets']) {
    const changes = (patch || {})[kind] || {}
    for (const n of Object.keys(changes)) {
      if (!src[kind].some((x) => String(x.number) === n)) throw new Error(`workshop sample has no ${kind} #${n}`)
    }
    out[kind] = src[kind].map((x) => (changes[x.number] ? { ...x, ...changes[x.number] } : x))
  }
  return out
}

// A storage stand-in, so the view never reads or writes the app's real localStorage.
export function memoryStore(initial = {}) {
  const m = new Map(Object.entries(initial))
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }
}
