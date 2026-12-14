// marvin#1739: opening MR Review draws the last list it saw at once; the live read replaces it behind.
import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import MrReview from '../src/components/MrReview.jsx'
import { savedOpenPrs, withLastGood, SAVED_PRS_KEY } from '../src/lib/last_good_prs.js'

const memStore = (init = {}) => {
  const m = new Map(Object.entries(init))
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }
}
const card = (repo, number, title) => ({ key: `${repo}#${number}`, repo, number, title, url: `https://github.com/${repo}/pull/${number}`, labels: [], canMerge: true, rawBody: 'big', images: ['x'] })

describe('savedOpenPrs: the first draw comes from the last good read', () => {
  it('is null before anything was saved, or when the save is not readable', () => {
    expect(savedOpenPrs(memStore())).toBeNull()
    expect(savedOpenPrs(memStore({ [SAVED_PRS_KEY]: 'not json' }))).toBeNull()
    expect(savedOpenPrs(memStore({ [SAVED_PRS_KEY]: JSON.stringify({ at: 1, value: [1, 2] }) }))).toBeNull()
    expect(savedOpenPrs(null)).toBeNull()
  })

  it('returns every repo\'s saved PRs, slimmed, each knowing its repo', () => {
    const s = memStore()
    withLastGood([card('o/a', 1, 'one'), card('o/b', 2, 'two')], { errors: [] }, s, 100)
    const rows = savedOpenPrs(s)
    expect(rows.map((p) => p.key).sort()).toEqual(['o/a#1', 'o/b#2'])
    expect(rows.every((p) => p.repo && p.rawBody === 'big' && !('images' in p))).toBe(true)
  })

  it('keeps the order the list was read in', () => {
    const s = memStore()
    withLastGood([card('o/b', 9, 'nine'), card('o/a', 1, 'one'), card('o/b', 3, 'three')], { errors: [] }, s, 100)
    expect(savedOpenPrs(s).map((p) => p.number)).toEqual([9, 1, 3])
  })

  it('an empty save (no PRs open) is an empty list, not null: nothing to wait for', () => {
    const s = memStore()
    withLastGood([], { errors: [] }, s, 100)
    expect(savedOpenPrs(s)).toEqual([])
  })

  it('skips junk rows instead of crashing', () => {
    const s = memStore({ [SAVED_PRS_KEY]: JSON.stringify({ at: 1, value: { 'o/a': { at: 1, prs: [null, 7, { key: 'o/a#1', number: 1, title: 't' }] }, 'o/b': null } }) })
    expect(savedOpenPrs(s)).toEqual([{ key: 'o/a#1', number: 1, title: 't', repo: 'o/a' }])
  })
})

describe('MR Review: the first render already has the saved list (#1739)', () => {
  let saved
  beforeEach(() => {
    saved = { window: globalThis.window }
    const store = memStore()
    withLastGood([card('G-Eskayo/marvin', 1585, 'marvin show links back')], { errors: [] }, store, 100)
    globalThis.window = { localStorage: store, api: { mr: {}, proposals: {} } }
  })
  afterEach(() => { globalThis.window = saved.window })

  it('shows the saved PR before any read has answered', () => {
    const html = renderToStaticMarkup(<MrReview />)
    expect(html).toContain('marvin show links back')
  })
})

describe('a saved card looks like the live one (#1739)', () => {
  it('keeps the 400-character preview (and whether it was cut) and the metrics table, not the rest', () => {
    const s = memStore()
    const long = { ...card('o/a', 1, 'one'), rawBody: 'x'.repeat(5000), hasSchema: true, evidence: { metrics: [{ name: 'tests', current: 3 }], raw: 'y'.repeat(9000) } }
    const sub = { ...card('o/a', 2, 'two'), hasSchema: true, evidence: { subsystem: 'merge', verdict: 'improved', device: 'mini', raw: 'z' } }
    withLastGood([long, sub], { errors: [] }, s, 100)
    const [p, q] = savedOpenPrs(s)
    expect(q.evidence).toEqual({ subsystem: 'merge', verdict: 'improved', device: 'mini' })
    expect(p.rawBody.length).toBe(401)
    expect(p.evidence).toEqual({ metrics: [{ name: 'tests', current: 3 }] })
    expect('images' in p).toBe(false)
  })

  it('a card with no body or evidence at all still draws', () => {
    const s = memStore({ [SAVED_PRS_KEY]: JSON.stringify({ at: 1, value: { 'o/a': { at: 1, prs: [{ key: 'o/a#1', number: 1, title: 'bare card', url: 'u', labels: [], hasSchema: true }] } } }) })
    const prev = globalThis.window
    globalThis.window = { localStorage: s, api: { mr: {}, proposals: {} } }
    try { expect(renderToStaticMarkup(<MrReview />)).toContain('bare card') } finally { globalThis.window = prev }
  })
})
