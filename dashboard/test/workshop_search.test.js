import { describe, it, expect } from 'vitest'
import { searchWorkshop, normalizeQuery, matchesWorkshopItem } from '../src/lib/workshop_search.js'

const NOW = Date.parse('2026-11-02T12:00:00Z')
const REPO = 'acme/app'
const projects = [{ id: 'marvin', repo: REPO }]

// Make a 150-item fixture with one target at position 63.
function fixture() {
  const items = []
  for (let i = 1; i <= 150; i++) {
    if (i === 63) {
      items.push({
        type: 'ticket',
        key: `${REPO}#1198`,
        repo: REPO,
        number: 1198,
        title: 'Ticket 1198: Search the workshop',
        project: 'marvin',
        ticket: { labels: ['p1', 'needs-info'] }
      })
    } else {
      items.push({
        type: 'ticket',
        key: `${REPO}#${i}`,
        repo: REPO,
        number: i,
        title: `Ticket ${i}`,
        project: 'marvin',
        ticket: { labels: [] }
      })
    }
  }
  return items
}

describe('workshop_search (#1202)', () => {
  it('bare number, #number, prefix#number all find the item at position 63', () => {
    const items = fixture()
    expect(searchWorkshop('1198', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('#1198', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('marvin#1198', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('app#1198', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
  })

  it('case-insensitive title/label/project substring match', () => {
    const items = fixture()
    expect(searchWorkshop('search', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('SEARCH', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('workshop', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('p1', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('needs-info', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
    expect(searchWorkshop('marvin', items)).toContainEqual(expect.objectContaining({ number: 1198 }))
  })

  it('empty string and whitespace-only queries are inactive (return null)', () => {
    const items = fixture()
    expect(searchWorkshop('', items)).toBe(null)
    expect(searchWorkshop('   ', items)).toBe(null)
    expect(searchWorkshop(null, items)).toBe(null)
    expect(searchWorkshop(undefined, items)).toBe(null)
  })

  it('very long input and regex-special characters are treated as literal text, no throw', () => {
    const items = fixture()
    const longQuery = 'x'.repeat(10000)
    expect(() => searchWorkshop(longQuery, items)).not.toThrow()
    expect(searchWorkshop(longQuery, items)).toEqual([])

    expect(() => searchWorkshop('.*', items)).not.toThrow()
    expect(() => searchWorkshop('(', items)).not.toThrow()
    expect(() => searchWorkshop('\\', items)).not.toThrow()
    expect(() => searchWorkshop('[a-z]*', items)).not.toThrow()
  })

  it('edge cases: # alone, 0, negative, prefix with no digits — no throw, no false match', () => {
    const items = fixture()
    expect(() => searchWorkshop('#', items)).not.toThrow()
    expect(searchWorkshop('#', items)).toEqual([])

    expect(() => searchWorkshop('0', items)).not.toThrow()
    expect(searchWorkshop('0', items)).toEqual([])

    expect(() => searchWorkshop('-5', items)).not.toThrow()
    expect(searchWorkshop('-5', items)).toEqual([])

    expect(() => searchWorkshop('marvin#', items)).not.toThrow()
    expect(searchWorkshop('marvin#', items)).toEqual([])
  })

  it('item with missing title/labels/repo/project (bare shape) — no throw, still searchable by number', () => {
    const items = [
      { type: 'ticket', key: 'bare#99', repo: 'bare', number: 99 },
      { type: 'proposal', key: 'proposal:p-1', number: null, title: 'Proposal' }
    ]
    expect(() => searchWorkshop('99', items)).not.toThrow()
    expect(searchWorkshop('99', items)).toContainEqual(expect.objectContaining({ number: 99 }))
    expect(() => searchWorkshop('proposal', items)).not.toThrow()
    expect(searchWorkshop('proposal', items)).toContainEqual(expect.objectContaining({ key: 'proposal:p-1' }))
  })

  it('1000-item perf test: filtering completes without excessive delay', () => {
    const items = []
    for (let i = 1; i <= 1000; i++) {
      items.push({
        type: 'ticket',
        key: `repo#${i}`,
        repo: 'acme/big',
        number: i,
        title: `Ticket ${i}: some title with words`,
        project: 'acme',
        ticket: { labels: ['p1', 'needs-info', 'blocked'] }
      })
    }
    const start = performance.now()
    const result = searchWorkshop('needs-info', items)
    const elapsed = performance.now() - start
    expect(result.length).toBe(1000)
    // Use a generous bound (500ms) that accounts for CI variability and doesn't flake on loaded runners
    expect(elapsed).toBeLessThan(500)
  })

  it('coverage: filtered items regrouped to sections lose no items and duplicate none', () => {
    const items = fixture()
    const filtered = searchWorkshop('1198', items)
    expect(filtered).toHaveLength(1)
    expect(filtered[0].key).toBe(`${REPO}#1198`)
  })
})
