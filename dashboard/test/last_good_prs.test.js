import { describe, it, expect } from 'vitest'
import { withLastGood, SAVED_PRS_KEY, SAVED_CARD } from '../src/lib/last_good_prs.js'

// marvin#1466 "How we'll try to break it": a gh read refused after a restart must not empty MR Review.
const A = 'G-Eskayo/marvin'
const B = 'G-Eskayo/nourished'
const pr = (repo, n, extra = {}) => ({ repo, number: n, key: `${repo}#${n}`, url: `https://github.com/${repo}/pull/${n}`, rawBody: 'x'.repeat(50), canMerge: true, ...extra })
const memStore = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), m } }
const paused = (repos) => ({ errors: repos.map((repo) => ({ repo, message: 'gh-gate: API rate limit: interactive call deferred, cooldown until 10:15' })) })

describe('withLastGood: the saved open PRs fill a repo GitHub turned away', () => {
  it('a restart while paused (the read answers []) shows the saved PRs, read-only, never an empty list', () => {
    const store = memStore()
    withLastGood([pr(A, 1), pr(B, 2)], { errors: [] }, store, 1000)
    const got = withLastGood([], paused([A, B]), store, 2000)
    expect(got.map((p) => p.number).sort()).toEqual([1, 2])
    for (const p of got) {
      expect(p).toMatchObject({ fromSaved: true, canMerge: false, readOnlyReason: SAVED_CARD, savedAt: 1000 })
      expect(p.rawBody.length).toBeLessThanOrEqual(401) // the card's preview only (#1739)
    }
  })
  it('a failing repo the main process still answered from memory is not doubled', () => {
    const store = memStore()
    withLastGood([pr(A, 1)], { errors: [] }, store, 1000)
    const got = withLastGood([pr(A, 1)], paused([A]), store, 2000)
    expect(got).toHaveLength(1)
    expect(got[0].fromSaved).toBeUndefined()
  })
  it('a failure never overwrites the saved copy; a good read with no PRs clears it', () => {
    const store = memStore()
    withLastGood([pr(A, 1)], { errors: [] }, store, 1000)
    withLastGood([], paused([A]), store, 2000)
    expect(withLastGood([], paused([A]), store, 3000)).toHaveLength(1)
    withLastGood([], { errors: [] }, store, 4000)
    expect(withLastGood([], paused([A]), store, 5000)).toEqual([])
  })
  it('no saved copy yet (fresh install): the empty list stays empty, for the banner to say "can\'t reach GitHub yet"', () => {
    expect(withLastGood([], paused([A]), memStore())).toEqual([])
  })
  it('junk, missing or throwing storage never breaks the list', () => {
    const junk = memStore()
    junk.setItem(SAVED_PRS_KEY, JSON.stringify({ at: 1, value: { [A]: { prs: 'nope' }, [B]: null } }))
    expect(withLastGood([pr(B, 3)], paused([A]), junk)).toHaveLength(1)
    const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('full') } }
    expect(withLastGood([pr(A, 1)], paused([B]), throwing)).toHaveLength(1)
    expect(withLastGood(null, null, null)).toEqual([])
  })
})
