import { describe, it, expect } from 'vitest'
import { dependencyRefs, openDependencies } from '../src/lib/ticket_dependencies.js'

describe('dependencyRefs', () => {
  it('extracts from inline "Blocked by #n" format', () => {
    const issue = { body: 'Blocked by #123' }
    expect(dependencyRefs(issue)).toEqual([123])
  })

  it('extracts multiple inline refs when each has own "Blocked by"', () => {
    const issue = { body: 'Blocked by #1 and also Blocked by #2' }
    expect(dependencyRefs(issue)).toEqual([1, 2])
  })

  it('extracts from ## Blocked by section with bullets', () => {
    const issue = {
      body: `## What to build
Something

## Blocked by
- #100
- #200
`
    }
    expect(dependencyRefs(issue)).toEqual([100, 200])
  })

  it('handles cross-repo refs like "marvin-instance#n"', () => {
    const issue = { body: 'Blocked by G-Eskayo/marvin#999' }
    expect(dependencyRefs(issue)).toEqual([999])
  })

  it('deduplicates refs', () => {
    const issue = { body: 'Blocked by #5 and Blocked by #5' }
    expect(dependencyRefs(issue)).toEqual([5])
  })

  it('returns empty array when no deps', () => {
    const issue = { body: 'No blockers' }
    expect(dependencyRefs(issue)).toEqual([])
  })

  it('returns empty array when body is empty or null', () => {
    expect(dependencyRefs({ body: '' })).toEqual([])
    expect(dependencyRefs({ body: null })).toEqual([])
    expect(dependencyRefs({})).toEqual([])
  })
})

describe('openDependencies', () => {
  it('returns only refs that are in the open set', () => {
    const issue = { body: 'Blocked by #1 and also Blocked by #2 and also Blocked by #3' }
    const openNumbers = new Set([1, 3, 5])
    expect(openDependencies(issue, openNumbers)).toEqual([1, 3])
  })

  it('filters out ignored numbers', () => {
    const issue = { body: 'Blocked by #1 and also Blocked by #2' }
    const openNumbers = new Set([1, 2, 3])
    const ignored = new Set([2])
    expect(openDependencies(issue, openNumbers, ignored)).toEqual([1])
  })

  it('handles empty open set', () => {
    const issue = { body: 'Blocked by #1 and also Blocked by #2' }
    expect(openDependencies(issue, new Set())).toEqual([])
  })

  it('handles empty ignored set', () => {
    const issue = { body: 'Blocked by #1 and also Blocked by #2' }
    const openNumbers = new Set([1, 2])
    expect(openDependencies(issue, openNumbers)).toEqual([1, 2])
  })
})
