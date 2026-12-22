// Sample data for the Health graph mock-up. Made up, but shaped like MARVIN's own checks. Every time is measured from
// NOW, so the page and its tests look the same on every run.

export const NOW = Date.parse('2026-12-21T19:00:00Z')
const MIN = 60000
const DAY = 24 * 60 * MIN
const ago = (minutes) => new Date(NOW - minutes * MIN).toISOString()

const ok = (minutes, by) => ({ at: ago(minutes), result: 'success', by })
const bad = (minutes, by, cause, step) => ({ at: ago(minutes), result: 'failed', by, cause, step })

// One check: `runs` newest first; `every` is how long it may go without running.
function check(module, id, title, runs, { every = DAY, missed = null, steps = null } = {}) {
  const last = runs[0]
  return {
    id, module, title, runs, steps,
    called: runs.length ? !missed : missed ? false : undefined,
    trigger: missed || last?.by || null,
    outcome: last?.result || null,
    cause: missed ? null : last?.cause || null,
    checked_at: missed ? ago(5) : last?.at || null,
    tolerance_ms: every,
  }
}

const NORMAL = [
  check('Code graph', 'graph-rebuild', 'Rebuild after a merge', [
    bad(12, 'a merge', 'Ran out of time', 'Reading changed files'), bad(95, 'a merge', 'Ran out of time', 'Reading changed files'),
    bad(300, 'a merge', 'Ran out of time', 'Reading changed files'), ok(560, 'the Rebuild button'), bad(900, 'a merge', 'Disk was full', 'Saving the graph'), ok(1500, 'a merge')],
  { steps: ['Merge noticed', 'Reading changed files', 'Linking them', 'Saving the graph'] }),
  check('Code graph', 'graph-query', 'Questions asked of the graph', [ok(3, 'an agent'), ok(20, 'an agent'), ok(41, 'an agent')]),
  check('Code graph', 'graph-worktree', 'Rebuild in a side copy', [ok(240, 'a commit')], { missed: 'a commit' }),
  check('Morning brief', 'brief-build', 'Build the brief', [ok(330, 'the 6:30 schedule'), ok(1770, 'the 6:30 schedule')]),
  check('Morning brief', 'brief-calendar', 'Read the calendar', [bad(330, 'the brief', 'No permission', 'Opening the calendar'), bad(1770, 'the brief', 'No permission', 'Opening the calendar')],
    { steps: ['Brief started', 'Opening the calendar', 'Reading today', 'Writing it up'] }),
  check('Merge queue', 'queue-tests', 'Test before merging', [ok(8, 'your approval'), ok(70, 'your approval'), bad(400, 'your approval', 'A test failed', 'Running the tests')]),
  check('Merge queue', 'queue-start', 'Start the next one', [ok(8, 'a merge')], { missed: 'the last merge' }),
  check('Voice', 'voice-listen', 'Hear the Dot', [ok(2, 'Hey Jarvis'), ok(9, 'Hey Jarvis')]),
  check('Voice', 'voice-speak', 'Speak through the Dot', [ok(2, 'a chat'), ok(15, 'a chat')]),
  check('Backups', 'backup-daily', 'Daily backup', [ok(4600, 'the 2:00 schedule'), ok(6040, 'the 2:00 schedule')]),
  check('Email sorting', 'mail-sort', 'Sort new mail', [ok(6, 'new mail'), ok(22, 'new mail')]),
  check('Email sorting', 'mail-dates', 'Turn emails into events', []),
]

// A busy day: 150 checks over 14 modules, always the same ones.
const BUSY_MODULES = ['Code graph', 'Morning brief', 'Merge queue', 'Voice', 'Backups', 'Email sorting', 'Tickets', 'Research feed',
  'Dashboard', 'Memory', 'Disk space', 'Calendar', 'Phone app', 'Health checks']
const CAUSES = ['Ran out of time', 'No network', 'No permission']
const BUSY = Array.from({ length: 150 }, (_, i) => {
  const m = i < 60 ? i % 14 : (i * i) % 14            // uneven, as real modules are
  const age = 3 + ((i * 37) % 600)
  const fails = [0, 2, 6].includes(m) && i % 5 === 0
  const late = m === 4 || (m === 10 && i % 3 === 0)
  const missed = [1, 7].includes(m) && i % 4 === 1 ? 'the schedule' : null
  const cause = CAUSES[i % 3]
  return check(BUSY_MODULES[m], `check-${i}`, `Check ${i + 1}`,
    fails ? [bad(age, 'the schedule', cause, 'Second step'), bad(age + 700, 'the schedule', cause, 'Second step')] : [ok(late ? age + 3000 : age, 'the schedule')], { missed })
})

export const FIXTURES = {
  normal: { title: 'A normal day', nodes: NORMAL },
  'hundreds-of-nodes': { title: 'A busy day', nodes: BUSY },
  'all-fine': { title: 'All fine', nodes: NORMAL.filter((n) => ['voice-listen', 'voice-speak', 'mail-sort', 'brief-build', 'graph-query', 'queue-tests'].includes(n.id)) },
  empty: { title: 'Nothing yet', nodes: [] },
  // Not offered on the page: records with parts missing.
  'malformed-record': { nodes: [{ id: 'incomplete-1' }, { id: 'incomplete-2', called: true }, { id: 'incomplete-3', called: false }, { id: 'incomplete-4', called: true, outcome: 'success', checked_at: 'not a date' }] },
}
