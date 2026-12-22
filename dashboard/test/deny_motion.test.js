import { describe, it, expect } from 'vitest'
// Workshop deny and section-move motion (marvin#1738, round 3 after the owner's decisions on PR 1740): two motions for
// two actions. A deny is the blue merge motion's mirror: an amber fill with the light bar on its leading edge crosses
// the card right to left, the closing sweep a third behind, then the gap closes. A section move (e.g. Your move to
// Waiting on something else) lifts the card, travels it to its new place while the rows make room, and sets it down.
// The mock-up's script sets globalThis.DenyMotion (a classic script, so the page opens from Finder).
import '../../docs/design/1738-workshop-deny-motion/deny_motion.js'
import { TIMING as MERGE_TIMING, REDUCED_MOVE as MERGE_REDUCED, LAG as MERGE_LAG } from '../src/lib/merge_motion.js'

const D = globalThis.DenyMotion
const find = (plan, row, name) => plan.phases.find((p) => p.row === row && p.name === name)
const rowOf = (plan, row) => plan.phases.filter((p) => p.row === row)
const at = (plan, row, t) => D.frame(rowOf(plan, row), t)
const range = (plan, step = 20) => Array.from({ length: Math.floor(plan.total / step) + 1 }, (_, i) => i * step)

describe('the deny is the merge motion\'s mirror', () => {
  it('uses the merge motion\'s sweep, lag, close and Reduce Motion move', () => {
    for (const k of ['sweep', 'close', 'gapOpen', 'fade']) expect(D.TIMING[k]).toBe(MERGE_TIMING[k])
    expect(D.LAG).toBe(MERGE_LAG)
    expect(D.REDUCED_MOVE).toBe(MERGE_REDUCED)
  })

  it('at merge pace, the fill and the closing sweep run exactly as the merge\'s do (about 0.78 s across)', () => {
    const plan = D.planDeny({ pace: 'merge' })
    const fill = find(plan, 'leave', 'fill'), clear = find(plan, 'leave', 'clear')
    expect([fill.start, fill.end]).toEqual([0, MERGE_TIMING.sweep])
    expect(clear.start).toBe(Math.round(MERGE_TIMING.sweep * MERGE_LAG))
    expect(clear.end - clear.start).toBe(MERGE_TIMING.sweep)
    expect(clear.end).toBeGreaterThan(740)
    expect(clear.end).toBeLessThan(820)
  })

  it('at the slower pace, crosses in 1.2 s with the same third-of-a-card lag', () => {
    const plan = D.planDeny({ pace: 'slower' })
    const fill = find(plan, 'leave', 'fill'), clear = find(plan, 'leave', 'clear')
    expect(clear.end).toBe(1200)
    expect(clear.start / (fill.end - fill.start)).toBeCloseTo(D.LAG, 2)
  })

  it('closes the gap after the closing sweep, at the merge\'s pace', () => {
    const plan = D.planDeny({})
    const clear = find(plan, 'leave', 'clear'), close = find(plan, 'leave', 'close')
    expect(close.start).toBe(clear.end)
    expect(close.end - close.start).toBe(MERGE_TIMING.close)
    expect(at(plan, 'leave', plan.total).height).toBe(0)
  })

  it('goes right to left: halfway, the left of the card still shows and the amber band rides its right-hand edge', () => {
    const plan = D.planDeny({})
    const fill = find(plan, 'leave', 'fill'), clear = find(plan, 'leave', 'clear')
    const f = at(plan, 'leave', (fill.start + clear.end) / 2)
    expect(plan.direction).toBe('rtl')
    expect(f.lo).toBe(0)
    expect(f.hi).toBeGreaterThan(0)
    expect(f.hi).toBeLessThan(100)
    expect(f.band.hi).toBeCloseTo(f.hi)
    expect(f.band.lo).toBeGreaterThan(0)
    const early = at(plan, 'leave', fill.start + 150), late = at(plan, 'leave', clear.end - 150)
    expect(late.band.lo).toBeLessThan(early.band.lo)
  })

  it('starts as the whole card and leaves nothing behind', () => {
    const plan = D.planDeny({})
    expect(at(plan, 'leave', 0)).toMatchObject({ lo: 0, hi: 100, band: null, height: 1 })
    const gone = at(plan, 'leave', find(plan, 'leave', 'clear').end)
    expect(gone.hi).toBe(0)
    expect(gone.band).toBeNull()
  })

  it('is amber with the light bar on its leading edge, the left, since it crosses right to left', () => {
    expect(D.AMBER.core).toBe('#f59e0b')
    const plan = D.planDeny({})
    const fill = find(plan, 'leave', 'fill')
    expect(at(plan, 'leave', (fill.start + fill.end) / 2).band.lightbar).toBe('left')
  })

  it('shows "↩ Sent back" on the band, or not, as picked', () => {
    const fill = find(D.planDeny({}), 'leave', 'fill')
    const t = (fill.start + fill.end) / 2
    expect(at(D.planDeny({ label: 'show' }), 'leave', t).label).toBeGreaterThan(0)
    const hidden = D.planDeny({ label: 'hide' })
    for (const s of range(hidden)) expect(at(hidden, 'leave', s).label).toBe(0)
    expect(D.LABEL).toBe('↩ Sent back')
  })

  it('has no travel and no arrival anywhere: the card only leaves', () => {
    const plan = D.planDeny({})
    expect(rowOf(plan, 'card')).toHaveLength(0)
    expect(rowOf(plan, 'dest')).toHaveLength(0)
  })

  it('refuses a pace or label it does not know', () => {
    expect(() => D.planDeny({ pace: 'warp' })).toThrow(/pace/)
    expect(() => D.planDeny({ label: 'maybe' })).toThrow(/label/)
  })
})

describe('a section move: lift, travel while the rows make room, set down', () => {
  const plan = D.planMove({})

  it('lifts, then travels, then sets down, one after another', () => {
    const lift = find(plan, 'card', 'lift'), travel = find(plan, 'card', 'travel'), set = find(plan, 'card', 'setDown')
    expect(lift.start).toBe(0)
    expect(travel.start).toBe(lift.end)
    expect(set.start).toBe(travel.end)
  })

  it('the rows make room during the travel: its old place closes and its new place opens over the same span', () => {
    const travel = find(plan, 'card', 'travel')
    const close = find(plan, 'source', 'close'), open = find(plan, 'dest', 'gapOpen')
    expect([close.start, close.end]).toEqual([travel.start, travel.end])
    expect([open.start, open.end]).toEqual([travel.start, travel.end])
    expect(at(plan, 'dest', travel.start).height).toBe(0)
    expect(at(plan, 'dest', travel.end).height).toBe(1)
    expect(at(plan, 'source', travel.end).height).toBe(0)
  })

  it('really travels: from its old place (0) to its new one (1), raised the whole way', () => {
    const travel = find(plan, 'card', 'travel')
    expect(at(plan, 'card', 0)).toMatchObject({ travel: 0, lift: 0 })
    const mid = at(plan, 'card', (travel.start + travel.end) / 2)
    expect(mid.travel).toBeGreaterThan(0)
    expect(mid.travel).toBeLessThan(1)
    expect(mid.lift).toBe(1)
    expect(at(plan, 'card', plan.total)).toMatchObject({ travel: 1, lift: 0 })
  })

  it('lifts subtly (1.02, soft shadow) or more (1.05, deep shadow), as picked', () => {
    const top = (p) => at(p, 'card', find(p, 'card', 'travel').start)
    expect(top(D.planMove({ lift: 'subtle' })).scale).toBeCloseTo(1.02)
    expect(top(D.planMove({ lift: 'pronounced' })).scale).toBeCloseTo(1.05)
    expect(top(D.planMove({ lift: 'pronounced' })).shadow).toBeGreaterThan(top(D.planMove({ lift: 'subtle' })).shadow)
    expect(at(plan, 'card', plan.total).scale).toBe(1)
  })

  it('goes straight, or bows out in a slight arc and comes back, as picked', () => {
    const straight = D.planMove({ path: 'straight' })
    for (const s of range(straight)) expect(at(straight, 'card', s).x).toBe(0)
    const arc = D.planMove({ path: 'arc' })
    const travel = find(arc, 'card', 'travel')
    expect(at(arc, 'card', (travel.start + travel.end) / 2).x).toBeGreaterThan(0)
    expect(at(arc, 'card', arc.total).x).toBe(0)
  })

  it('has no amber and no "Sent back": a move is not a deny', () => {
    for (const s of range(plan)) expect(at(plan, 'card', s).label).toBe(0)
    expect(rowOf(plan, 'leave')).toHaveLength(0)
  })

  it('refuses a lift or path it does not know', () => {
    expect(() => D.planMove({ lift: 'huge' })).toThrow(/lift/)
    expect(() => D.planMove({ path: 'loop' })).toThrow(/path/)
  })
})

describe('Reduce Motion', () => {
  it('deny: a fade, then the 0.2 s close; no band; the words still show', () => {
    const plan = D.planDeny({ reduced: true })
    const fade = find(plan, 'leave', 'fade'), close = find(plan, 'leave', 'close')
    expect(close.start).toBe(fade.end)
    expect(close.end - close.start).toBe(D.REDUCED_MOVE)
    for (const s of range(plan)) expect(at(plan, 'leave', s).band).toBeNull()
    expect(at(plan, 'leave', (fade.start + fade.end) / 2).label).toBeGreaterThan(0)
  })

  it('move: no lift and no travel; a fade where it was, 0.2 s moves, and a fade in at its new place', () => {
    const plan = D.planMove({ reduced: true, lift: 'pronounced', path: 'arc' })
    for (const s of range(plan)) {
      const c = at(plan, 'card', s)
      expect(c.scale).toBe(1)
      expect(c.x).toBe(0)
      expect(c.travel).toBe(1)
    }
    expect(find(plan, 'leave', 'close').end - find(plan, 'leave', 'close').start).toBe(D.REDUCED_MOVE)
    expect(find(plan, 'dest', 'gapOpen').end - find(plan, 'dest', 'gapOpen').start).toBe(D.REDUCED_MOVE)
  })
})
