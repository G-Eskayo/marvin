import { describe, it, expect } from 'vitest'
import { buildNow } from '../src/lib/next_step.js'

describe('buildNow with unblocks', () => {
  it('builds without error with empty sources', () => {
    const sources = { prs: [], tickets: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)
    expect(result.items).toEqual([])
    expect(result.sections).toBeDefined()
  })

  it('builds with single ticket', () => {
    const tickets = [
      { number: 1, state: 'OPEN', repo: 'o/r', title: 'Ticket 1', labels: [], body: '', createdAt: '2026-01-01T00:00:00Z', column: 'backlog' }
    ]
    const sources = { tickets, prs: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)

    expect(result.items.length).toBe(1)
    const item1 = result.items[0]
    expect(item1.number).toBe(1)
  })

  it('handles multiple tickets across repos', () => {
    const tickets = [
      { number: 1, state: 'OPEN', repo: 'o/r1', title: 'T1', labels: [], column: 'backlog', createdAt: '2026-01-01T00:00:00Z' },
      { number: 1, state: 'OPEN', repo: 'o/r2', title: 'T1', labels: [], column: 'backlog', createdAt: '2026-01-01T00:00:00Z' }
    ]
    const sources = { tickets, prs: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)

    expect(result.items.length).toBe(2)
    expect(result.items.some((i) => i.repo === 'o/r1')).toBe(true)
    expect(result.items.some((i) => i.repo === 'o/r2')).toBe(true)
  })

  it('provides unblocks when available', () => {
    const tickets = [
      { number: 1, state: 'OPEN', repo: 'o/r', title: 'Blocker', labels: [{ name: 'ready-for-human' }], column: 'backlog', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' },
      { number: 2, state: 'OPEN', repo: 'o/r', title: 'Blocked', labels: [], body: 'Blocked by #1', column: 'blocked', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }
    ]
    const sources = { tickets, prs: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)

    const item1 = result.items.find((i) => i.number === 1)
    expect(item1).toBeDefined()
    expect(item1.step.section).toBe('yours')
    expect(item1.unblocks).toBeDefined()
    expect(item1.unblocks.count).toBe(1)
    expect(item1.unblocks.items).toHaveLength(1)
    expect(item1.unblocks.items[0].number).toBe(2)
    expect(item1.unblocks.items[0].title).toBe('Blocked')
  })

  it('handles diamond dependency graph without duplicates', () => {
    // Diamond: 1 → 2, 1 → 3, 2 → 4, 3 → 4
    // Starting from 1, should unblock 2, 3, 4 (not 4 twice)
    const tickets = [
      { number: 1, state: 'OPEN', repo: 'o/r', title: 'Root', labels: [{ name: 'ready-for-human' }], column: 'backlog', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' },
      { number: 2, state: 'OPEN', repo: 'o/r', title: 'L1-A', labels: [], body: 'Blocked by #1', column: 'blocked', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' },
      { number: 3, state: 'OPEN', repo: 'o/r', title: 'L1-B', labels: [], body: 'Blocked by #1', column: 'blocked', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' },
      { number: 4, state: 'OPEN', repo: 'o/r', title: 'L2-Final', labels: [], body: 'Blocked by #2 #3', column: 'blocked', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }
    ]
    const sources = { tickets, prs: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)

    const item1 = result.items.find((i) => i.number === 1)
    expect(item1.step.section).toBe('yours')
    expect(item1.unblocks.count).toBe(3)
    expect(item1.unblocks.items).toHaveLength(3)
    expect(item1.unblocks.items.map((i) => i.number)).toEqual([2, 3, 4])
    // Ensure no duplicates in the items list (critical for React keys)
    const numbers = item1.unblocks.items.map((i) => i.number)
    expect(numbers).toEqual([...new Set(numbers)])
  })

  it('limits unblocks to 3 items in display', () => {
    const tickets = [
      { number: 1, state: 'OPEN', repo: 'o/r', title: 'Blocker', labels: [{ name: 'ready-for-human' }], column: 'backlog', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }
    ]
    // Add 10 blocked items
    for (let i = 2; i <= 11; i++) {
      tickets.push({
        number: i,
        state: 'OPEN',
        repo: 'o/r',
        title: `Blocked #${i}`,
        labels: [],
        body: `Blocked by #1`,
        column: 'blocked',
        createdAt: '2026-01-01T00:00:00Z',
        updatedAt: '2026-01-01T00:00:00Z'
      })
    }
    const sources = { tickets, prs: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)

    const item1 = result.items.find((i) => i.number === 1)
    expect(item1.unblocks.count).toBe(10) // Count is total
    expect(item1.unblocks.items).toHaveLength(3) // But display only 3
    expect(item1.unblocks.items.map((i) => i.number)).toEqual([2, 3, 4])
  })

  it('recognizes labels with { name } structure (regression for label mapping fix)', () => {
    // This test ensures that labels with { name: 'x' } structure are properly recognized
    // by ticketStep, which previously didn't map labels correctly
    const tickets = [
      { number: 1, state: 'OPEN', repo: 'o/r', title: 'Task', labels: [{ name: 'ready-for-human' }], column: 'backlog', createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }
    ]
    const sources = { tickets, prs: [], projects: [], running: [], queue: [], proposals: [], events: new Map() }
    const result = buildNow(sources)

    const item1 = result.items.find((i) => i.number === 1)
    expect(item1.step.section).toBe('yours')
    expect(item1.step.verb).toBe('Your task')
  })
})
