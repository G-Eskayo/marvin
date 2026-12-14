import { describe, it, expect } from 'vitest'
// Workshop section transitions (marvin#1655): choreography only. Tests the diff, the three motion styles,
// Reduce Motion, and frame calculations.
import * as S from '../../docs/design/1655-workshop-section-motion/section_motion.js'

const phase = (plan, name, extra = {}) =>
  plan.phases.find((p) => p.name === name && Object.entries(extra).every(([k, v]) => p[k] === v))

describe('diffSections: identifying moves, enters and leaves', () => {
  it('detects items that moved to a different section', () => {
    const prev = { a: { section: 'yours', key: 'a' }, b: { section: 'marvin', key: 'b' } }
    const next = { a: { section: 'marvin', key: 'a' }, b: { section: 'yours', key: 'b' } }
    const diff = S.diffSections(prev, next)
    expect(diff.moves).toHaveLength(2)
    expect(diff.enters).toHaveLength(0)
    expect(diff.leaves).toHaveLength(0)
  })

  it('detects items that entered (new keys)', () => {
    const prev = { a: { section: 'yours', key: 'a' } }
    const next = { a: { section: 'yours', key: 'a' }, b: { section: 'marvin', key: 'b' } }
    const diff = S.diffSections(prev, next)
    expect(diff.enters).toHaveLength(1)
    expect(diff.enters[0].key).toBe('b')
    expect(diff.moves).toHaveLength(0)
    expect(diff.leaves).toHaveLength(0)
  })

  it('detects items that left (removed keys)', () => {
    const prev = { a: { section: 'yours', key: 'a' }, b: { section: 'marvin', key: 'b' } }
    const next = { a: { section: 'yours', key: 'a' } }
    const diff = S.diffSections(prev, next)
    expect(diff.leaves).toHaveLength(1)
    expect(diff.leaves[0].key).toBe('b')
    expect(diff.moves).toHaveLength(0)
    expect(diff.enters).toHaveLength(0)
  })

  it('excludes locked items from moves (e.g. in-merge cards stay in place)', () => {
    const prev = { a: { section: 'yours', key: 'a' }, b: { section: 'marvin', key: 'b' } }
    const next = { a: { section: 'marvin', key: 'a' }, b: { section: 'yours', key: 'b' } }
    const diff = S.diffSections(prev, next, { excludeKeys: new Set(['a']) })
    expect(diff.moves).toHaveLength(1)
    expect(diff.moves[0].key).toBe('b')
  })

  it('excludeKeys removes items from the move list even when they change sections', () => {
    const prev = { locked: { section: 'yours', key: 'locked' }, free: { section: 'marvin', key: 'free' } }
    const next = { locked: { section: 'marvin', key: 'locked' }, free: { section: 'yours', key: 'free' } }
    const diff = S.diffSections(prev, next, { excludeKeys: new Set(['locked']) })
    // locked changed but is excluded, so only free moves
    expect(diff.moves).toHaveLength(1)
    expect(diff.moves[0].key).toBe('free')
  })

  it('detects collapsed state changes as moves', () => {
    const prev = { proj1: { section: 'yours', collapsed: false, key: 'proj1' } }
    const next = { proj1: { section: 'yours', collapsed: true, key: 'proj1' } }
    const diff = S.diffSections(prev, next)
    expect(diff.moves).toHaveLength(1)
  })
})

describe('planSlide: sections slide in place', () => {
  it('planDiff generates slide phases for moves', () => {
    const diff = {
      moves: [
        { key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }
      ],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'slide', reduced: false })
    expect(result.phases).toHaveLength(1)
    expect(result.phases[0].name).toBe('slide')
    expect(result.phases[0].kind).toBe('move')
  })

  it('Reduce Motion keeps its 0.2 s move', () => {
    expect(S.REDUCED_MOVE).toBe(200)
  })

  it('builds phases for a move: a slide phase with the right timing', () => {
    const diff = {
      moves: [
        { key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } },
        { key: 'm2', prev: { section: 'marvin' }, next: { section: 'next' } }
      ],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'slide', reduced: false })
    expect(result.phases).toHaveLength(2)
    expect(result.phases[0].name).toBe('slide')
    expect(result.phases[1].name).toBe('slide')
    expect(result.total).toBeLessThanOrEqual(S.TIMING.slide + 100)
  })

  it('Reduce Motion has shorter phases with slide name', () => {
    const diff = {
      moves: [{ key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'slide', reduced: true })
    expect(result.phases).toHaveLength(1)
    expect(result.phases[0].name).toBe('slide')
    expect(result.phases[0].end).toBe(S.REDUCED_MOVE)
  })
})

describe('planLiftAndLand: lifting and re-landing', () => {
  it('planDiff generates lift, stack, and land phases for moves', () => {
    const diff = {
      moves: [
        { key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }
      ],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'liftAndLand', reduced: false })
    expect(result.phases).toHaveLength(3)
    expect(result.phases[0].name).toBe('lift')
    expect(result.phases[1].name).toBe('stack')
    expect(result.phases[2].name).toBe('land')
  })

  it('the motion stays brisk: about 1–1.3 s total', () => {
    const diff = {
      moves: [
        { key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }
      ],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'liftAndLand', reduced: false })
    expect(result.total).toBeGreaterThanOrEqual(1000)
    expect(result.total).toBeLessThanOrEqual(1500)
  })

  it('builds phases with lift, stack and land in sequence', () => {
    const diff = {
      moves: [{ key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'liftAndLand', reduced: false })
    expect(result.phases).toHaveLength(3)
    expect(result.phases[0].name).toBe('lift')
    expect(result.phases[1].name).toBe('stack')
    expect(result.phases[2].name).toBe('land')
    // All phases should start at 0 and be sequential
    expect(result.phases[0].start).toBe(0)
    expect(result.phases[1].start).toBe(result.phases[0].end)
    expect(result.phases[2].start).toBe(result.phases[1].end)
  })
})

describe('planCrossfadeTrace: crossfading with traces', () => {
  it('planDiff generates fadeOut, trace, and fadeIn phases for moves', () => {
    const diff = {
      moves: [
        { key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }
      ],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'crossfadeTrace', reduced: false })
    expect(result.phases).toHaveLength(3)
    expect(result.phases[0].name).toBe('fadeOut')
    expect(result.phases[1].name).toBe('trace')
    expect(result.phases[2].name).toBe('fadeIn')
  })

  it('the motion is rapid: fadeOut → trace → fadeIn, about 0.6–0.9 s', () => {
    const diff = {
      moves: [
        { key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }
      ],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'crossfadeTrace', reduced: false })
    expect(result.total).toBeGreaterThanOrEqual(600)
    expect(result.total).toBeLessThanOrEqual(900)
  })

  it('builds phases with fadeOut, trace and fadeIn', () => {
    const diff = {
      moves: [{ key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }],
      enters: [],
      leaves: []
    }
    const result = S.planDiff(diff, { style: 'crossfadeTrace', reduced: false })
    expect(result.phases).toHaveLength(3)
    expect(result.phases[0].name).toBe('fadeOut')
    expect(result.phases[1].name).toBe('trace')
    expect(result.phases[2].name).toBe('fadeIn')
  })
})

describe('frame: entering items start invisible', () => {
  it('for a liftAndLand enter, starts at opacity 0 and animates to 1 during land', () => {
    const phases = [
      { name: 'lift', start: 0, end: 100, kind: 'enter' },
      { name: 'stack', start: 100, end: 200, kind: 'enter' },
      { name: 'land', start: 200, end: 300, kind: 'enter' }
    ]
    expect(S.frame(phases, 0, 'liftAndLand').opacity).toBe(0)
    expect(S.frame(phases, 100, 'liftAndLand').opacity).toBe(0)
    expect(S.frame(phases, 200, 'liftAndLand').opacity).toBeCloseTo(0, 1)
    expect(S.frame(phases, 250, 'liftAndLand').opacity).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 300, 'liftAndLand').opacity).toBe(1)
  })

  it('for a crossfadeTrace enter, starts at opacity 0 and animates during fadeIn', () => {
    const phases = [
      { name: 'fadeOut', start: 0, end: 100, kind: 'enter' },
      { name: 'trace', start: 100, end: 200, kind: 'enter' },
      { name: 'fadeIn', start: 200, end: 300, kind: 'enter' }
    ]
    expect(S.frame(phases, 0, 'crossfadeTrace').opacity).toBe(0)
    expect(S.frame(phases, 100, 'crossfadeTrace').opacity).toBe(0)
    expect(S.frame(phases, 200, 'crossfadeTrace').opacity).toBeCloseTo(0, 1)
    expect(S.frame(phases, 250, 'crossfadeTrace').opacity).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 300, 'crossfadeTrace').opacity).toBe(1)
  })
})

describe('frame: what a section looks like at time t', () => {
  it('for a slide move, height animates 0→1, stays 1 after', () => {
    const phases = [{ name: 'slide', start: 0, end: 100, kind: 'move' }]
    expect(S.frame(phases, 0, 'slide').height).toBe(0)
    expect(S.frame(phases, 50, 'slide').height).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 100, 'slide').height).toBe(1)
    expect(S.frame(phases, 150, 'slide').height).toBe(1)
    expect(S.frame(phases, 100, 'slide').opacity).toBe(1)
  })

  it('for a slide leave, height animates 1→0, stays 0 after', () => {
    const phases = [{ name: 'slide', start: 0, end: 100, kind: 'leave' }]
    expect(S.frame(phases, 0, 'slide').height).toBe(1)
    expect(S.frame(phases, 50, 'slide').height).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 100, 'slide').height).toBe(0)
    expect(S.frame(phases, 150, 'slide').height).toBe(0)
    expect(S.frame(phases, 150, 'slide').opacity).toBe(0)
  })

  it('for an enter, section is hidden before first phase and visible after', () => {
    const phases = [{ name: 'slide', start: 100, end: 200, kind: 'enter' }]
    expect(S.frame(phases, 0, 'slide').opacity).toBe(0)
    expect(S.frame(phases, 0, 'slide').height).toBe(0)
    expect(S.frame(phases, 100, 'slide').height).toBeCloseTo(0, 1)
    expect(S.frame(phases, 150, 'slide').height).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 200, 'slide').height).toBe(1)
  })

  it('for a liftAndLand, lift fades out (1→0), stack keeps opacity 0, land fades in (0→1)', () => {
    const phases = [
      { name: 'lift', start: 0, end: 100, kind: 'move' },
      { name: 'stack', start: 100, end: 200, kind: 'move' },
      { name: 'land', start: 200, end: 300, kind: 'move' }
    ]
    expect(S.frame(phases, 0, 'liftAndLand').opacity).toBe(1)
    expect(S.frame(phases, 50, 'liftAndLand').opacity).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 100, 'liftAndLand').opacity).toBeCloseTo(0, 1)
    expect(S.frame(phases, 150, 'liftAndLand').opacity).toBeCloseTo(0, 1)
    expect(S.frame(phases, 200, 'liftAndLand').opacity).toBeCloseTo(0, 1)
    expect(S.frame(phases, 250, 'liftAndLand').opacity).toBeCloseTo(0.5, 1)
    expect(S.frame(phases, 300, 'liftAndLand').opacity).toBe(1)
  })

  it('for a crossfadeTrace, trace shows only during the trace phase', () => {
    const phases = [
      { name: 'fadeOut', start: 0, end: 100, kind: 'move' },
      { name: 'trace', start: 100, end: 200, kind: 'move' },
      { name: 'fadeIn', start: 200, end: 300, kind: 'move' }
    ]
    expect(S.frame(phases, 0, 'crossfadeTrace').trace).toBe(false)
    expect(S.frame(phases, 50, 'crossfadeTrace').trace).toBe(false)
    expect(S.frame(phases, 100, 'crossfadeTrace').trace).toBe(true)
    expect(S.frame(phases, 150, 'crossfadeTrace').trace).toBe(true)
    expect(S.frame(phases, 200, 'crossfadeTrace').trace).toBe(false)
    expect(S.frame(phases, 250, 'crossfadeTrace').trace).toBe(false)
  })
})

describe('timings', () => {
  it('every timing is based on the merge_motion SPEED (0.8x round 2)', () => {
    expect(S.SPEED).toBeCloseTo(1.3 * 0.8)
    for (const [k, base] of Object.entries(S.BASE)) {
      expect(S.TIMING[k]).toBe(Math.round(base * S.SPEED))
    }
  })

  it('Reduce Motion is consistent across all styles: 200ms per move', () => {
    const diff = { moves: [{ key: 'm1', prev: { section: 'yours' }, next: { section: 'marvin' } }], enters: [], leaves: [] }

    const slideReduced = S.planDiff(diff, { style: 'slide', reduced: true })
    expect(slideReduced.total).toBe(S.REDUCED_MOVE)

    const liftReduced = S.planDiff(diff, { style: 'liftAndLand', reduced: true })
    expect(liftReduced.total).toBe(S.REDUCED_MOVE)

    const fadeReduced = S.planDiff(diff, { style: 'crossfadeTrace', reduced: true })
    expect(fadeReduced.total).toBe(S.REDUCED_MOVE)
  })
})

// Review finding on PR #1673: a leaving item shared the move branch, so it faded out in the first phase and faded
// back to full in the second (a visible pop-back) before vanishing at the end. A leave stays gone once faded.
describe('frame: a leaving item never comes back mid-animation', () => {
  const ph = (kind, names) => names.map(([name, start, end]) => ({ kind, name, start, end }))
  it.each([
    ['liftAndLand', [['lift', 0, 100], ['land', 100, 200]]],
    ['crossfadeTrace', [['fadeOut', 0, 100], ['trace', 100, 150], ['fadeIn', 150, 250]]]
  ])('%s: opacity only falls, and is 0 from the end of the fade-out on', (style, names) => {
    const phases = ph('leave', names)
    const end = phases[phases.length - 1].end
    let last = 1
    for (let t = 0; t < end; t += 5) {
      const o = S.frame(phases, t, style).opacity
      expect(o, `t=${t}`).toBeLessThanOrEqual(last + 1e-9)
      last = o
    }
    expect(S.frame(phases, 100, style).opacity).toBe(0)
    expect(S.frame(phases, end - 1, style).opacity).toBe(0)
  })
  it.each([
    ['liftAndLand', [['lift', 0, 100], ['land', 100, 200]], 200],
    ['crossfadeTrace', [['fadeOut', 0, 100], ['trace', 100, 150], ['fadeIn', 150, 250]], 250]
  ])('%s: a moving item still fades out and back in, ending fully visible', (style, names, end) => {
    const phases = ph('move', names)
    expect(S.frame(phases, 99, style).opacity).toBeLessThan(0.05)
    expect(S.frame(phases, end, style).opacity).toBe(1)
  })
})
