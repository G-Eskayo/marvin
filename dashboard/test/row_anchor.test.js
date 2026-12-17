import { describe, it, expect } from 'vitest'
import { resolveRowAnchor } from '../src/lib/row_anchor.js'

describe('resolveRowAnchor', () => {
  const list = [
    { id: 'a', name: 'Alice' },
    { id: 'b', name: 'Bob' },
    { id: 'c', name: 'Charlie' },
    { id: 'd', name: 'Dave' },
    { id: 'e', name: 'Eve' }
  ]
  const keyOf = (item) => item.id

  it('returns the item if its key is found', () => {
    const result = resolveRowAnchor(list, { key: 'c', index: 999 }, keyOf)
    expect(result?.id).toBe('c')
  })

  it('falls back to the index if the key is not found', () => {
    const result = resolveRowAnchor(list, { key: 'z', index: 2 }, keyOf)
    expect(result?.id).toBe('c') // list[2]
  })

  it('clamps the index to the list bounds', () => {
    expect(resolveRowAnchor(list, { key: 'z', index: 999 }, keyOf)?.id).toBe('e') // list[4], clamped
    expect(resolveRowAnchor(list, { key: 'z', index: -10 }, keyOf)?.id).toBe('a') // list[0], clamped
  })

  it('truncates a non-integer index', () => {
    const result = resolveRowAnchor(list, { key: 'z', index: 2.9 }, keyOf)
    expect(result?.id).toBe('c') // list[2], not list[3]
  })

  it('handles null/undefined anchor gracefully', () => {
    expect(resolveRowAnchor(list, { key: null, index: 1 }, keyOf)?.id).toBe('b')
    expect(resolveRowAnchor(list, { index: 1 }, keyOf)?.id).toBe('b')
  })

  it('defaults to index 0 if index is not a valid number', () => {
    expect(resolveRowAnchor(list, { key: 'z', index: 'not-a-number' }, keyOf)?.id).toBe('a')
    expect(resolveRowAnchor(list, { key: 'z', index: NaN }, keyOf)?.id).toBe('a')
  })

  it('returns null for an empty list', () => {
    expect(resolveRowAnchor([], { key: 'a', index: 0 }, keyOf)).toBe(null)
  })

  it('returns null for a non-array list', () => {
    expect(resolveRowAnchor(null, { key: 'a', index: 0 }, keyOf)).toBe(null)
    expect(resolveRowAnchor(undefined, { key: 'a', index: 0 }, keyOf)).toBe(null)
  })

  it('key takes precedence over index when found', () => {
    // Even though index is wrong, the key is found, so we return the keyed item
    const result = resolveRowAnchor(list, { key: 'e', index: 0 }, keyOf)
    expect(result?.id).toBe('e')
  })
})
