import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import { ticketRepoOf } from '../src/lib/ticket_repo.js'

// marvin#1446: marvin#167 lives in G-Eskayo/marvin but is labelled project:marvin-mobile, so it shows on the
// marvin-mobile board. Opening it asked `gh issue view 167 --repo G-Eskayo/marvin-mobile` and failed.
const BOARD = 'G-Eskayo/marvin-mobile'

describe('ticketRepoOf', () => {
  it('a cross-project card is read from its own repo', () => {
    expect(ticketRepoOf({ number: 167, repo: 'G-Eskayo/marvin' }, BOARD)).toBe('G-Eskayo/marvin')
  })
  it('a same-repo card, or one with no repo, uses the board repo', () => {
    expect(ticketRepoOf({ number: 3, repo: BOARD }, BOARD)).toBe(BOARD)
    expect(ticketRepoOf({ number: 3 }, BOARD)).toBe(BOARD)
    expect(ticketRepoOf({ number: 3, repo: '' }, BOARD)).toBe(BOARD)
    expect(ticketRepoOf({ number: 3, repo: null }, BOARD)).toBe(BOARD)
  })
  it('a malformed card repo is never silently swapped for the board repo (it would read the wrong ticket)', () => {
    for (const bad of ['marvin', 'a/b/c', '../etc', 'G-Eskayo/marvin --repo x', 42, {}]) {
      expect(() => ticketRepoOf({ number: 167, repo: bad }, BOARD)).toThrow(/repo/)
    }
  })
  it('no card at all falls back to the board', () => {
    expect(ticketRepoOf(null, BOARD)).toBe(BOARD)
  })
})

describe('ProjectBoard reads every ticket from the ticket repo', () => {
  const src = readFileSync(new URL('../src/components/ProjectBoard.jsx', import.meta.url), 'utf8')
  it('the ticket view renames the board repo and derives the ticket repo from the card', () => {
    expect(src).toMatch(/function TicketDrilldown\(\{ repo: boardRepo,/)
    expect(src).toMatch(/repo = ticketRepoOf\(card, boardRepo\)/)
  })
  it('a card on the board reads its timeline from its own repo', () => {
    expect(src).toMatch(/ticketRepo = ticketRepoOf\(card, repo\)/)
  })
})
