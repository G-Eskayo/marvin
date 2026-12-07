import { describe, it, expect } from 'vitest'
import { blocksGraph, transitiveUnblocks } from '../src/lib/unblocks.js'

describe('blocksGraph', () => {
  it('builds an empty graph with no tickets', () => {
    expect(blocksGraph([], 'o/r')).toEqual({})
  })

  it('builds a graph with simple blockers', () => {
    const tickets = [
      { number: 1, state: 'OPEN', labels: [], body: 'Work' },
      { number: 2, state: 'OPEN', labels: [], body: 'Blocked by #1' }
    ]
    const graph = blocksGraph(tickets, 'o/r')
    expect(graph[1]).toEqual([2])
    expect(graph[2]).toBeUndefined()
  })

  it('excludes held tickets from the graph', () => {
    const tickets = [
      { number: 1, state: 'OPEN', labels: [{ name: 'hold' }], body: 'Work' },
      { number: 2, state: 'OPEN', labels: [], body: 'Blocked by #1' }
    ]
    const graph = blocksGraph(tickets, 'o/r')
    expect(graph[1]).toBeUndefined()
  })

  it('excludes not-planned tickets from the graph', () => {
    const tickets = [
      { number: 1, state: 'CLOSED', stateReason: 'NOT_PLANNED', labels: [], body: 'Work' },
      { number: 2, state: 'OPEN', labels: [], body: 'Blocked by #1' }
    ]
    const graph = blocksGraph(tickets, 'o/r')
    expect(graph[1]).toBeUndefined()
  })

  it('excludes closed tickets from blocking others', () => {
    const tickets = [
      { number: 1, state: 'CLOSED', stateReason: 'COMPLETED', labels: [], body: 'Work' },
      { number: 2, state: 'OPEN', labels: [], body: 'Blocked by #1' }
    ]
    const graph = blocksGraph(tickets, 'o/r')
    expect(graph[1]).toBeUndefined()
  })

  it('handles multiple blockers on same ticket using section format', () => {
    const tickets = [
      { number: 1, state: 'OPEN', labels: [], body: 'Work' },
      { number: 2, state: 'OPEN', labels: [], body: 'Work' },
      { number: 3, state: 'OPEN', labels: [], body: `## Blocked by\n- #1\n- #2` }
    ]
    const graph = blocksGraph(tickets, 'o/r')
    expect(graph[1]).toEqual([3])
    expect(graph[2]).toEqual([3])
  })

  it('preserves isOpen check: state === OPEN exactly', () => {
    const tickets = [
      { number: 1, state: 'OPEN', labels: [], body: 'Work' },
      { number: 2, state: 'open', labels: [], body: 'Blocked by #1' } // lowercase
    ]
    const graph = blocksGraph(tickets, 'o/r')
    // #2 should not be in the graph because its state is 'open' not 'OPEN'
    expect(graph[1]).toBeUndefined()
  })
})

describe('transitiveUnblocks', () => {
  it('finds tickets directly unblocked by a given ticket', () => {
    const graph = { 1: [2, 3] }
    const tickets = [
      { number: 1, title: 'First' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(2)
    expect(result.items).toEqual([
      { repo: 'o/r', number: 2, title: 'Second' },
      { repo: 'o/r', number: 3, title: 'Third' }
    ])
  })

  it('finds transitively unblocked tickets via BFS', () => {
    const graph = { 1: [2], 2: [3], 3: [4] }
    const tickets = [
      { number: 1, title: 'First' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' },
      { number: 4, title: 'Fourth', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(3)
    expect(result.items.map((i) => i.number)).toEqual([2, 3, 4])
  })

  it('limits items to 3', () => {
    const graph = { 1: [2, 3, 4, 5, 6] }
    const tickets = [
      { number: 1, title: 'First' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' },
      { number: 4, title: 'Fourth', repo: 'o/r' },
      { number: 5, title: 'Fifth', repo: 'o/r' },
      { number: 6, title: 'Sixth', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(5)
    expect(result.items.length).toBe(3)
  })

  it('sorts items by number', () => {
    const graph = { 1: [5, 2, 10, 3] }
    const tickets = [
      { number: 1, title: 'First' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' },
      { number: 5, title: 'Fifth', repo: 'o/r' },
      { number: 10, title: 'Tenth', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.items.map((i) => i.number)).toEqual([2, 3, 5])
  })

  it('excludes the starting ticket from results', () => {
    const graph = { 1: [2] }
    const tickets = [
      { number: 1, title: 'First', repo: 'o/r' },
      { number: 2, title: 'Second', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.items.some((i) => i.number === 1)).toBe(false)
  })

  it('handles cycles in the graph', () => {
    const graph = { 1: [2], 2: [3], 3: [1] }
    const tickets = [
      { number: 1, title: 'First', repo: 'o/r' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(2)
    expect(result.items.map((i) => i.number)).toEqual([2, 3])
  })

  it('returns empty when ticket has no unblocks', () => {
    const graph = {}
    const tickets = [{ number: 1, title: 'First' }]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(0)
    expect(result.items).toEqual([])
  })

  it('handles diamond graph without duplicates (regression for fix)', () => {
    // Diamond: 1 → 2, 1 → 3, 2 → 4, 3 → 4
    // Before fix: #4 would appear twice in items due to late visited marking
    // After fix: #4 appears exactly once
    const graph = { 1: [2, 3], 2: [4], 3: [4] }
    const tickets = [
      { number: 1, title: 'Root' },
      { number: 2, title: 'L1-A', repo: 'o/r' },
      { number: 3, title: 'L1-B', repo: 'o/r' },
      { number: 4, title: 'L2-Final', repo: 'o/r' }
    ]
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(3)
    expect(result.items).toHaveLength(3)
    expect(result.items.map((i) => i.number)).toEqual([2, 3, 4])
    // Ensure no duplicate React keys
    const numbers = result.items.map((i) => i.number)
    expect(numbers).toEqual([...new Set(numbers)])
  })

  it('works with Map input for O(1) lookups (optimization)', () => {
    const graph = { 1: [2, 3] }
    const tickets = [
      { number: 1, title: 'First' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' }
    ]
    const ticketMap = new Map(tickets.map((t) => [t.number, t]))
    const result = transitiveUnblocks(1, 'o/r', graph, ticketMap)
    expect(result.count).toBe(2)
    expect(result.items.map((i) => i.number)).toEqual([2, 3])
  })

  it('handles array input for backwards compatibility', () => {
    const graph = { 1: [2, 3] }
    const tickets = [
      { number: 1, title: 'First' },
      { number: 2, title: 'Second', repo: 'o/r' },
      { number: 3, title: 'Third', repo: 'o/r' }
    ]
    // Pass array directly (old API)
    const result = transitiveUnblocks(1, 'o/r', graph, tickets)
    expect(result.count).toBe(2)
    expect(result.items.map((i) => i.number)).toEqual([2, 3])
  })
})
