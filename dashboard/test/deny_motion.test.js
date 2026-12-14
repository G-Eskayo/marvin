import { describe, it, expect } from 'vitest'
// Workshop deny and section-move motion (marvin#1738, round 2 after the owner's comment on PR 1740): a deny fades the
// card out from its right edge to its left; a card changing section lifts, travels to its new place while the rows there
// make room, and sets down. The mock-up's script sets globalThis.DenyMotion (a classic script, so the page opens from
// Finder).
import '../../docs/design/1738-workshop-deny-motion/deny_motion.js'
import { TIMING as MERGE_TIMING, REDUCED_MOVE as MERGE_REDUCED, LAG as MERGE_LAG } from '../src/lib/merge_motion.js'

const D = globalThis.DenyMotion
const find = (plan, row, name) => plan.phases.find((p) => p.row === row && p.name === name)
const rowOf = (plan, row) => plan.phases.filter((p) => p.row === row)
const at = (plan, row, t) => D.frame(rowOf(plan, row), t)
const range = (plan, step = 20) => Array.from({ length: Math.floor(plan.total / step) + 1 }, (_, i) => i * step)

describe('same family as the merge motion', () => {
  it('keeps the merge motion\'s close, gap and Reduce Motion move', () => {
    for (const k of ['sweep', 'close', 'gapOpen', 'fade']) expect(D.TIMING[k]).toBe(MERGE_TIMING[k])
    expect(D.REDUCED_MOVE).toBe(MERGE_REDUCED)
    expect(D.LAG).toBe(MERGE_LAG)
  })

  it('offers the fade at the merge\'s pace (its sweep plus the trailing third, about 0.78 s) or slower (1.2 s)', () => {
    expect(D.FADE.merge).toBe(MERGE_TIMING.sweep + Math.round(MERGE_TIMING.sweep * MERGE_LAG))
    expect(D.FADE.merge).toBeGreaterThan(740)
    expect(D.FADE.merge).toBeLessThan(820)
    expect(D.FADE.slower).toBe(1200)
  })

  it('refuses an answer it does not know, instead of playing something else', () => {
    expect(() => D.planDeny({ sequence: 'explode' })).toThrow(/sequence/)
    expect(() => D.planDeny({ pace: 'warp' })).toThrow(/pace/)
    expect(() => D.planDeny({ lift: 'huge' })).toThrow(/lift/)
    expect(() => D.planDeny({ path: 'loop' })).toThrow(/path/)
  })
})

describe('the deny fade: right edge to left, no band', () => {
  const plan = D.planLeave({ pace: 'merge' })

  it('starts fully visible and wipes away from the right first', () => {
    expect(D.alphaAt(at(plan, 'leave', 0), 99)).toBe(1)
    expect(D.alphaAt(at(plan, 'leave', 0), 1)).toBe(1)
    const fade = find(plan, 'leave', 'fade')
    const mid = at(plan, 'leave', (fade.start + fade.end) / 2)
    expect(D.alphaAt(mid, 90)).toBeLessThan(D.alphaAt(mid, 10))
  })

  it('has a soft edge (a gradient, not a hard cut) that moves leftward', () => {
    const fade = find(plan, 'leave', 'fade')
    const mid = at(plan, 'leave', (fade.start + fade.end) / 2)
    const soft = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100].map((x) => D.alphaAt(mid, x)).filter((a) => a > 0 && a < 1)
    expect(soft.length).toBeGreaterThan(0)
    const early = at(plan, 'leave', fade.start + 150), late = at(plan, 'leave', fade.end - 150)
    expect(late.mask.edge).toBeLessThan(early.mask.edge)
    expect(mid.band).toBeUndefined()
  })

  it('is gone everywhere when the fade ends, then the gap closes', () => {
    const fade = find(plan, 'leave', 'fade'), close = find(plan, 'leave', 'close')
    for (const x of [0, 50, 100]) expect(D.alphaAt(at(plan, 'leave', fade.end), x)).toBe(0)
    expect(close.start).toBe(fade.end)
    expect(at(plan, 'leave', plan.total).height).toBe(0)
  })

  it('takes the pace that was picked', () => {
    const slow = D.planLeave({ pace: 'slower' })
    const f = find(slow, 'leave', 'fade')
    expect(f.end - f.start).toBe(D.FADE.slower)
  })

  it('shows "↩ Sent back" while it fades, or never, as picked', () => {
    const fade = find(plan, 'leave', 'fade')
    const t = (fade.start + fade.end) / 2
    expect(at(D.planLeave({ label: 'show' }), 'leave', t).label).toBeGreaterThan(0)
    for (const s of range(D.planLeave({ label: 'hide' }))) expect(at(D.planLeave({ label: 'hide' }), 'leave', s).label).toBe(0)
    expect(D.LABEL).toBe('↩ Sent back')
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

  it('really travels: the card goes from its old place (0) to its new one (1), raised the whole way', () => {
    const travel = find(plan, 'card', 'travel')
    expect(at(plan, 'card', 0)).toMatchObject({ travel: 0, lift: 0 })
    const mid = at(plan, 'card', (travel.start + travel.end) / 2)
    expect(mid.travel).toBeGreaterThan(0)
    expect(mid.travel).toBeLessThan(1)
    expect(mid.lift).toBe(1)
    expect(at(plan, 'card', plan.total)).toMatchObject({ travel: 1, lift: 0 })
  })

  it('lifts subtly (1.02 and a soft shadow) or more (1.05 and a deep shadow), as picked', () => {
    const top = (p) => at(p, 'card', find(p, 'card', 'travel').start)
    expect(top(D.planMove({ lift: 'subtle' })).scale).toBeCloseTo(1.02)
    expect(top(D.planMove({ lift: 'pronounced' })).scale).toBeCloseTo(1.05)
    expect(top(D.planMove({ lift: 'pronounced' })).shadow).toBeGreaterThan(top(D.planMove({ lift: 'subtle' })).shadow)
    expect(at(plan, 'card', plan.total).scale).toBe(1)
  })

  it('goes straight, or bows out in a slight arc and comes back, as picked', () => {
    for (const s of range(D.planMove({ path: 'straight' }))) expect(at(D.planMove({ path: 'straight' }), 'card', s).x).toBe(0)
    const arc = D.planMove({ path: 'arc' })
    const travel = find(arc, 'card', 'travel')
    expect(at(arc, 'card', (travel.start + travel.end) / 2).x).toBeGreaterThan(0)
    expect(at(arc, 'card', arc.total).x).toBe(0)
  })
})

describe('the deny sequence: the owner picks', () => {
  it('lift and travel only: the denied card travels to "MARVIN is on it" with no fade at all', () => {
    const plan = D.planDeny({ sequence: 'travelOnly' })
    expect(find(plan, 'leave', 'fade')).toBeUndefined()
    expect(find(plan, 'card', 'travel')).toBeDefined()
  })

  it('fade out, then land: the card fades right to left, then sets down in its new place without travelling', () => {
    const plan = D.planDeny({ sequence: 'fadeThenLand' })
    const fade = find(plan, 'leave', 'fade'), open = find(plan, 'dest', 'gapOpen')
    expect(fade.start).toBe(0)
    expect(open.start).toBe(fade.end)
    expect(find(plan, 'card', 'travel')).toBeUndefined()
    const appear = find(plan, 'card', 'appear'), set = find(plan, 'card', 'setDown')
    const during = at(plan, 'card', (appear.start + appear.end) / 2)
    expect(during.travel).toBe(1) // already at its new place
    expect(during.lift).toBe(1)
    expect(during.opacity).toBeGreaterThan(0)
    expect(during.opacity).toBeLessThan(1)
    expect(set.start).toBe(appear.end)
    expect(at(plan, 'card', plan.total)).toMatchObject({ lift: 0, opacity: 1, travel: 1 })
  })

  it('the card is not drawn at its new place before it gets there', () => {
    const plan = D.planDeny({ sequence: 'fadeThenLand' })
    expect(at(plan, 'card', 0).opacity).toBe(0)
  })
})

describe('Reduce Motion', () => {
  for (const sequence of D.SEQUENCES) {
    it(`${sequence}: no wipe, no lift, no travel; a fade and 0.2 s moves; the words still show`, () => {
      const plan = D.planDeny({ sequence, reduced: true, path: 'arc', lift: 'pronounced' })
      for (const s of range(plan)) {
        const c = at(plan, 'card', s)
        expect(c.scale).toBe(1)
        expect(c.x).toBe(0)
        expect(c.travel).toBe(1) // drawn at its new place, never moving across the list
        expect(at(plan, 'leave', s).mask).toBeNull()
      }
      expect(find(plan, 'leave', 'close').end - find(plan, 'leave', 'close').start).toBe(D.REDUCED_MOVE)
      expect(find(plan, 'dest', 'gapOpen').end - find(plan, 'dest', 'gapOpen').start).toBe(D.REDUCED_MOVE)
      const fade = find(plan, 'leave', 'fade')
      expect(at(plan, 'leave', (fade.start + fade.end) / 2).label).toBeGreaterThan(0)
    })
  }
})
