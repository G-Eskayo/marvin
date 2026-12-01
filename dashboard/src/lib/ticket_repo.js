// The repo a board card's ticket lives in (marvin#1446). A board also shows tickets from other repos that carry its
// project label (ADR 0060, boards.js fetchCrossProjectIssues), and those cards carry their own `repo`. Reading one from
// the board's repo asks for the wrong ticket (or one that doesn't exist), so a malformed repo is refused, never
// swapped for the board's.
const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/

export function ticketRepoOf(card, boardRepo) {
  const own = card?.repo
  if (own === undefined || own === null || own === '') return boardRepo
  if (typeof own !== 'string' || !REPO_RE.test(own) || own.includes('..')) throw new Error(`card #${card?.number} has a malformed repo: ${String(own).slice(0, 80)}`)
  return own
}
