// Parity checklist for Workshop audit (#864): compares the capabilities present in the old views
// (Activity and MR Review) with what's present in the new unified Workshop tab.
// Each row tracks: capability name, where it was in the old interface, and whether it's covered
// in Workshop (home) or intentionally deferred (expectedMissing).

export const PARITY_CHECKLIST = [
  { capability: 'Open tickets list', from: 'Activity tab, Now section', home: true },
  { capability: 'Open tickets by project', from: 'Activity tab, grouping toggle', home: true },
  { capability: 'Ticket status and stage', from: 'Activity tab, row cards', home: true },
  { capability: 'Open PRs list', from: 'MR Review tab, Open view', home: true },
  { capability: 'PR evidence and checks', from: 'MR Review tab, card body', expectedMissing: '#864' },
  { capability: 'PR approval/deny actions', from: 'MR Review tab, card actions', home: true },
  { capability: 'PR queue position', from: 'MR Review tab, queue line', expectedMissing: '#864' },
  { capability: 'PR merged history', from: 'MR Review tab, Merged view', expectedMissing: '#864' },
  { capability: 'Proposals view', from: 'MR Review tab, Proposals view', expectedMissing: '#864' },
  { capability: 'Stuck items (stalled over limit)', from: 'Activity tab, Stuck section', home: true },
  { capability: 'MARVIN in-motion work', from: 'Activity tab, MARVIN section', home: true },
  { capability: 'Next in queue', from: 'Activity tab, Next section', home: true },
  { capability: 'Health and machine status', from: 'Health tab', expectedMissing: '#867' },
  { capability: 'Helper assignment and tabs', from: 'MR Review tab, helper chips', expectedMissing: '#1503' },
  { capability: 'Parity check (board sync)', from: 'MR Review tab, parity banner', home: true },
  { capability: 'Auto-merge shadow report', from: 'MR Review tab, AM banner', home: true }
]

// Rows where the capability is expected to be missing in the current release.
export function uncoveredRows() {
  return PARITY_CHECKLIST.filter((row) => row.expectedMissing)
}
