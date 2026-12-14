import { describe, it, expect } from 'vitest'
// Workshop deny motion (marvin#1738): choreography only. A denied PR leaves its row (Return sweep or Rewind) and arrives
// under "MARVIN is on it" with one of the three #1655 section moves. The mock-up's script sets globalThis.DenyMotion
// (a classic script, so the page opens from Finder).
import '../../docs/design/1738-workshop-deny-motion/deny_motion.js'
import { TIMING as MERGE_TIMING, REDUCED_MOVE as MERGE_REDUCED, LAG as MERGE_LAG } from '../src/lib/merge_motion.js'

const D = globalThis.DenyMotion
const find = (plan, row, name) => plan.phases.find((p) => p.row === row && p.name === name)
const rowPhases = (plan, row) => plan.phases.filter((p) => p.row === row)
const at = (plan, row, t, lit) => D.frame(rowPhases(plan, row), t, { lit })

describe('same family as the merge motion', () => {
  it('uses the merge motion\'s pace, lag and Reduce Motion move, so the two read as one family', () => {
    for (const k of ['sweep', 'close', 'gapOpen', 'fade']) expect(D.TIMING[k]).toBe(MERGE_TIMING[k])
    expect(D.REDUCED_MOVE).toBe(MERGE_REDUCED)
    expect(D.LAG).toBe(MERGE_LAG)
  })

  it('refuses an option or arrival it does not know, instead of playing nothing', () => {
    expect(() => D.planDeny({ option: 'explode' })).toThrow(/option/)
    expect(() => D.planDeny({ arrival: 'teleport' })).toThrow(/arrival/)
  })
})

describe('Return sweep: the merge motion in reverse', () => {
  const plan = D.planDeny({ option: 'returnSweep', arrival: 'slide' })

  it('runs the fill, then the closing sweep a third of a card behind, then the gap closes', () => {
    const fill = find(plan, 'leave', 'fill'), clear = find(plan, 'leave', 'clear'), close = find(plan, 'leave', 'close')
    expect(fill.start).toBe(0)
    expect(clear.start).toBe(Math.round(D.TIMING.sweep * D.LAG))
    expect(close.start).toBe(clear.end)
    expect(plan.direction).toBe('rtl')
  })

  it('crosses right to left: mid-sweep the left of the card still shows, the amber band on its right-hand edge', () => {
    const fill = find(plan, 'leave', 'fill'), clear = find(plan, 'leave', 'clear')
    const f = at(plan, 'leave', (fill.start + clear.end) / 2) // halfway across
    expect(f.lo).toBe(0)
    expect(f.hi).toBeGreaterThan(0)
    expect(f.hi).toBeLessThan(100)
    expect(f.band.hi).toBeCloseTo(f.hi) // the closing sweep is the card's right-hand edge
    expect(f.band.lo).toBeGreaterThan(0)
    expect(f.band.lo).toBeLessThan(f.band.hi)
  })

  it('moves the band leftward over time (the mirror of merging, which moves right)', () => {
    const fill = find(plan, 'leave', 'fill'), clear = find(plan, 'leave', 'clear')
    const early = at(plan, 'leave', fill.start + 150), late = at(plan, 'leave', clear.end - 150)
    expect(late.band.lo).toBeLessThan(early.band.lo)
  })

  it('starts as the whole card and ends with nothing left and no space', () => {
    expect(at(plan, 'leave', 0)).toMatchObject({ lo: 0, hi: 100, height: 1, opacity: 1 })
    const end = at(plan, 'leave', plan.total)
    expect(end.hi).toBe(0)
    expect(end.band).toBeNull()
    expect(end.height).toBe(0)
  })

  it('says "Sent back" in words while it sweeps, so amber is never the only signal', () => {
    const fill = find(plan, 'leave', 'fill')
    expect(at(plan, 'leave', (fill.start + fill.end) / 2).label).toBeGreaterThan(0)
    expect(D.LABEL).toBe('↩ Sent back')
  })
})

describe('Rewind: the stage bar empties right to left', () => {
  const plan = D.planDeny({ option: 'rewind', arrival: 'slide' })

  it('empties the lit segments back to the start, then fades, then the gap closes', () => {
    const unwind = find(plan, 'leave', 'unwind'), fade = find(plan, 'leave', 'fade'), close = find(plan, 'leave', 'close')
    expect(unwind.start).toBe(0)
    expect(unwind.end - unwind.start).toBe(D.TIMING.sweep)
    expect(fade.start).toBe(unwind.end)
    expect(close.start).toBe(fade.end)
  })

  it('never fills back up: the lit count only goes down, from what was lit to none', () => {
    const unwind = find(plan, 'leave', 'unwind')
    let last = Infinity
    for (let t = 0; t <= unwind.end; t += 20) {
      const lit = at(plan, 'leave', t, 6).lit
      expect(lit).toBeLessThanOrEqual(last)
      last = lit
    }
    expect(at(plan, 'leave', 0, 6).lit).toBe(6)
    expect(at(plan, 'leave', unwind.end, 6).lit).toBe(0)
  })

  it('has no sweep band, and says "Sent back" while it rewinds', () => {
    const unwind = find(plan, 'leave', 'unwind')
    const f = at(plan, 'leave', (unwind.start + unwind.end) / 2, 6)
    expect(f.band).toBeNull()
    expect(f.label).toBeGreaterThan(0)
  })
})

describe('arriving under "MARVIN is on it": the three #1655 section moves', () => {
  for (const option of D.OPTIONS) {
    for (const arrival of D.ARRIVALS) {
      it(`${option} + ${arrival}: takes no space until the card has gone, then is fully there at the end`, () => {
        const plan = D.planDeny({ option, arrival })
        const first = Math.min(...rowPhases(plan, 'arrive').map((p) => p.start))
        expect(first).toBe(plan.gone)
        expect(at(plan, 'arrive', first - 1).height).toBe(0)
        expect(at(plan, 'arrive', plan.total)).toMatchObject({ height: 1, opacity: 1, y: 0, trace: false })
      })
    }
  }

  it('Slide: the space opens and the row comes in with it', () => {
    const plan = D.planDeny({ option: 'returnSweep', arrival: 'slide' })
    const slide = find(plan, 'arrive', 'slide')
    const mid = at(plan, 'arrive', (slide.start + slide.end) / 2)
    expect(mid.height).toBeGreaterThan(0)
    expect(mid.height).toBeLessThan(1)
  })

  it('Lift and Land: the row lands from above, fading in as it drops', () => {
    const plan = D.planDeny({ option: 'returnSweep', arrival: 'liftAndLand' })
    const land = find(plan, 'arrive', 'land')
    const mid = at(plan, 'arrive', (land.start + land.end) / 2)
    expect(mid.y).toBeLessThan(0)
    expect(mid.opacity).toBeGreaterThan(0)
    expect(mid.opacity).toBeLessThan(1)
  })

  it('Crossfade with Trace: an outline marks the spot before the row fades in', () => {
    const plan = D.planDeny({ option: 'returnSweep', arrival: 'crossfadeTrace' })
    const trace = find(plan, 'arrive', 'trace'), fadeIn = find(plan, 'arrive', 'fadeIn')
    const during = at(plan, 'arrive', (trace.start + trace.end) / 2)
    expect(during.trace).toBe(true)
    expect(during.opacity).toBe(0)
    expect(fadeIn.start).toBe(trace.end)
  })
})

describe('Reduce Motion', () => {
  for (const option of D.OPTIONS) {
    it(`${option}: a fade, then the 0.2 s gap close; no sweep, no rewind, no drop; still says "Sent back"`, () => {
      const plan = D.planDeny({ option, arrival: 'liftAndLand', reduced: true })
      const fade = find(plan, 'leave', 'fade'), close = find(plan, 'leave', 'close')
      expect(fade.start).toBe(0)
      expect(close.start).toBe(fade.end)
      expect(close.end - close.start).toBe(D.REDUCED_MOVE)
      expect(find(plan, 'arrive', 'gapOpen').end - find(plan, 'arrive', 'gapOpen').start).toBe(D.REDUCED_MOVE)
      for (let t = 0; t <= plan.total; t += 20) {
        expect(at(plan, 'leave', t, 6).band).toBeNull()
        expect(at(plan, 'arrive', t).y).toBe(0)
      }
      expect(at(plan, 'leave', 0, 6).lit).toBe(6)
      expect(at(plan, 'leave', fade.end / 2).label).toBeGreaterThan(0)
    })
  }
})
