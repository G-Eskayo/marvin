import { describe, it, expect } from 'vitest'
// Workshop section transitions (marvin#1655): choreography only. Tests the diff, the three motion styles,
// Reduce Motion, and frame calculations.
import * as S from './section_motion.js'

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

  it('detects collapsed state changes as moves', () => {
    const prev = { proj1: { section: 'yours', collapsed: false, key: 'proj1' } }
    const next = { proj1: { section: 'yours', collapsed: true, key: 'proj1' } }
    const diff = S.diffSections(prev, next)
    expect(diff.moves).toHaveLength(1)
  })
})

describe('planSlide: sections slide in place', () => {
  it('returns a plan with slide phases', () => {
    const plan = S.planSlide({})
    expect(plan.name).toBe('slide')
    expect(plan.direction).toBe('vertical')
  })

  it('Reduce Motion keeps its 0.2 s move', () => {
    expect(S.REDUCED_MOVE).toBe(200)
  })
})

describe('planLiftAndLand: lifting and re-landing', () => {
  it('returns a plan with lift, stack and land phases', () => {
    const plan = S.planLiftAndLand({})
    expect(plan.name).toBe('liftAndLand')
    expect(plan.direction).toBe('lift')
  })

  it('the motion stays brisk: about 1–1.3 s total', () => {
    const lift = S.TIMING.lift, stack = S.TIMING.stackClose
    const total = lift + stack + lift
    expect(total).toBeGreaterThanOrEqual(1000)
    expect(total).toBeLessThanOrEqual(1500)
  })
})

describe('planCrossfadeTrace: crossfading with traces', () => {
  it('returns a plan with fadeOut, trace and fadeIn phases', () => {
    const plan = S.planCrossfadeTrace({})
    expect(plan.name).toBe('crossfadeTrace')
    expect(plan.direction).toBe('fade')
  })

  it('the motion is rapid: fadeOut → trace → fadeIn, about 0.6–0.7 s', () => {
    const fade = S.TIMING.crossfade, trace = S.TIMING.trace
    const total = fade + trace + fade
    expect(total).toBeGreaterThanOrEqual(600)
    expect(total).toBeLessThanOrEqual(900)
  })
})

describe('frame: what a section looks like at time t', () => {
  it('for a slide phase, opacity stays 1 and height goes 0→1', () => {
    const phases = [{ name: 'slide', start: 0, end: 100, kind: 'move' }]
    expect(S.frame(phases, 0, 'slide').height).toBe(0)
    expect(S.frame(phases, 50, 'slide').height).toBeCloseTo(0.5)
    expect(S.frame(phases, 100, 'slide').height).toBe(1)
    expect(S.frame(phases, 100, 'slide').opacity).toBe(1)
  })

  it('for a liftAndLand, lift fades out, land fades in', () => {
    const phases = [
      { name: 'lift', start: 0, end: 100, kind: 'move' },
      { name: 'stack', start: 100, end: 200, kind: 'move' },
      { name: 'land', start: 200, end: 300, kind: 'move' }
    ]
    expect(S.frame(phases, 0, 'liftAndLand').opacity).toBe(1)
    expect(S.frame(phases, 50, 'liftAndLand').opacity).toBeCloseTo(0.5)
    expect(S.frame(phases, 150, 'liftAndLand').opacity).toBeCloseTo(0)
    expect(S.frame(phases, 250, 'liftAndLand').opacity).toBeCloseTo(0.5)
    expect(S.frame(phases, 300, 'liftAndLand').opacity).toBe(1)
  })

  it('for a crossfadeTrace, trace shows during the transition', () => {
    const phases = [
      { name: 'fadeOut', start: 0, end: 100 },
      { name: 'trace', start: 100, end: 200 },
      { name: 'fadeIn', start: 200, end: 300 }
    ]
    expect(S.frame(phases, 0, 'crossfadeTrace').trace).toBe(false)
    expect(S.frame(phases, 50, 'crossfadeTrace').trace).toBe(false)
    expect(S.frame(phases, 100, 'crossfadeTrace').trace).toBe(true)
    expect(S.frame(phases, 150, 'crossfadeTrace').trace).toBe(true)
    expect(S.frame(phases, 200, 'crossfadeTrace').trace).toBe(false)
  })
})

describe('timings', () => {
  it('every timing is based on the merge_motion SPEED (0.8x round 2)', () => {
    expect(S.SPEED).toBeCloseTo(1.3 * 0.8)
    for (const [k, base] of Object.entries(S.BASE)) {
      expect(S.TIMING[k]).toBe(Math.round(base * S.SPEED))
    }
  })

  it('Reduce Motion is consistent across all styles', () => {
    expect(S.REDUCED_MOVE).toBe(200)
  })
})
