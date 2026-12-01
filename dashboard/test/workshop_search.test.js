import { describe, it, expect } from 'vitest'
import { searchWorkshop, numberMatches, itemNumbers } from '../src/lib/workshop_search.js'

describe('workshop_search', () => {
  describe('numberMatches', () => {
    it('extracts a trailing number from a query', () => {
      expect(numberMatches('123')).toEqual({ type: 'number', value: 123 })
      expect(numberMatches('app#456')).toEqual({ type: 'number', value: 456 })
      expect(numberMatches('acme/app#789')).toEqual({ type: 'number', value: 789 })
    })

    it('returns null if query is not number-shaped', () => {
      expect(numberMatches('search')).toEqual(null)
      expect(numberMatches('build')).toEqual(null)
      expect(numberMatches('')).toEqual(null)
    })
  })

  describe('itemNumbers', () => {
    it('returns the item\'s own number', () => {
      const item = { number: 123, type: 'ticket', covers: [] }
      expect(itemNumbers(item)).toContain(123)
    })

    it('includes ticket number for PRs that reference a ticket', () => {
      const item = { number: 50, type: 'pr', ticketNumber: 123, covers: [] }
      expect(itemNumbers(item)).toEqual([50, 123])
    })

    it('extracts numbers from covered keys', () => {
      const item = { number: 50, type: 'pr', ticketNumber: null, covers: ['app#123', 'app#456'] }
      expect(itemNumbers(item)).toEqual(expect.arrayContaining([50, 123, 456]))
    })
  })

  describe('searchWorkshop', () => {
    const items = [
      { key: 'app#1', number: 1, type: 'ticket', title: 'Build search', ticketNumber: null, covers: [], step: { section: 'yours' } },
      { key: 'app#2', number: 2, type: 'ticket', title: 'Fix bugs', ticketNumber: null, covers: [], step: { section: 'marvin' } },
      { key: 'app#50', number: 50, type: 'pr', title: 'Implement search', ticketNumber: 3, covers: ['app#3'], step: { section: 'yours' } },
      { key: 'app#3', number: 3, type: 'ticket', title: 'Search design', ticketNumber: null, covers: [], step: { section: 'waiting' } },
    ]

    it('matches empty query as no matches', () => {
      const result = searchWorkshop('', items)
      expect(result.matches.size).toBe(0)
      expect(result.sections.size).toBe(0)
    })

    it('matches by ticket number', () => {
      const result = searchWorkshop('1', items)
      expect(result.matches.has('app#1')).toBe(true)
      expect(result.sections.has('yours')).toBe(true)
    })

    it('matches by PR number', () => {
      const result = searchWorkshop('50', items)
      expect(result.matches.has('app#50')).toBe(true)
    })

    it('matches by ticket number referenced by PR (closed ticket)', () => {
      const result = searchWorkshop('3', items)
      expect(result.matches.has('app#50')).toBe(true) // PR #50 closes #3
      expect(result.matches.has('app#3')).toBe(false) // The ticket itself is waiting, excluded from results
    })

    it('matches by text (case-insensitive substring), but not waiting items', () => {
      const result = searchWorkshop('search', items)
      expect(result.matches.has('app#1')).toBe(true) // "Build search"
      expect(result.matches.has('app#50')).toBe(true) // "Implement search"
      expect(result.matches.has('app#3')).toBe(false) // "Search design" is in waiting, excluded from search
    })

    it('matches by text with uppercase query', () => {
      const result = searchWorkshop('SEARCH', items)
      expect(result.matches.has('app#1')).toBe(true)
    })

    it('matches items in "yours", "marvin", "next", "stuck" but not "waiting"', () => {
      const result = searchWorkshop('search', items)
      // All items matching "search" include the waiting item, but sections excludes waiting
      expect(result.sections.has('waiting')).toBe(false)
    })

    it('returns sections only for matched items (not waiting)', () => {
      const result = searchWorkshop('build', items)
      expect(result.sections.has('yours')).toBe(true)
      expect(result.sections.has('waiting')).toBe(false)
    })
  })
})
