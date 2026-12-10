// Workshop section transitions (marvin#1655): choreography only, no DOM. Classic IIFE for the prototype.
// Sets globalThis.SectionMotion.
;(function (root) {
  'use strict'

  const SPEED = 1.3 * 0.8
  const BASE = {
    slide: 320, lift: 400, stackClose: 280, crossfade: 240, trace: 160, gap: 240
  }
  const TIMING = Object.fromEntries(Object.entries(BASE).map(([k, v]) => [k, Math.round(v * SPEED)]))
  const REDUCED_MOVE = 200

  const at = (name, start, duration, extra) => Object.assign({ name, start, end: start + duration }, extra)
  const totalOf = (phases) => (phases.length ? Math.max(...phases.map((p) => p.end)) : 0)
  const shift = (phases, by) => phases.map((p) => Object.assign({}, p, { start: p.start + by, end: p.end + by }))
  const tag = (phases, extra) => phases.map((p) => Object.assign({}, p, extra))

  function diffSections(prevFrame, nextFrame, { excludeKeys = new Set() } = {}) {
    const moves = [], enters = [], leaves = []
    const nextKeys = new Set(Object.keys(nextFrame))
    const prevKeys = new Set(Object.keys(prevFrame))

    for (const key of prevKeys) {
      if (excludeKeys.has(key)) continue
      if (nextKeys.has(key)) {
        const prev = prevFrame[key], next = nextFrame[key]
        if (prev.section !== next.section || prev.collapsed !== next.collapsed) moves.push({ key, prev, next })
      } else {
        leaves.push({ key, prev: prevFrame[key] })
      }
    }

    for (const key of nextKeys) {
      if (!prevKeys.has(key)) enters.push({ key, next: nextFrame[key] })
    }

    return { moves, enters, leaves }
  }

  function planSlide({ reduced = false } = {}) { return { name: 'slide', direction: 'vertical', reduced } }
  function planLiftAndLand({ reduced = false } = {}) { return { name: 'liftAndLand', direction: 'lift', reduced } }
  function planCrossfadeTrace({ reduced = false } = {}) { return { name: 'crossfadeTrace', direction: 'fade', reduced } }

  function phasesForMove(prev, next, offset, reduced, style) {
    const phases = []
    if (reduced) {
      if (style === 'slide') {
        phases.push(at('slide', offset, REDUCED_MOVE, { kind: 'move' }))
      } else if (style === 'liftAndLand') {
        phases.push(at('lift', offset, REDUCED_MOVE, { kind: 'move' }))
        phases.push(at('land', offset + REDUCED_MOVE, 0, { kind: 'move' }))
      } else if (style === 'crossfadeTrace') {
        phases.push(at('fadeOut', offset, REDUCED_MOVE, { kind: 'move' }))
        phases.push(at('fadeIn', offset + REDUCED_MOVE, 0, { kind: 'move' }))
      }
      return phases
    }

    if (style === 'slide') {
      phases.push(at('slide', offset, TIMING.slide, { kind: 'move', prev, next }))
    } else if (style === 'liftAndLand') {
      phases.push(at('lift', offset, TIMING.lift, { kind: 'move' }))
      phases.push(at('stack', offset + TIMING.lift, TIMING.stackClose, { kind: 'move' }))
      phases.push(at('land', offset + TIMING.lift + TIMING.stackClose, TIMING.lift, { kind: 'move' }))
    } else if (style === 'crossfadeTrace') {
      phases.push(at('fadeOut', offset, TIMING.crossfade, { kind: 'move' }))
      phases.push(at('trace', offset + TIMING.crossfade, TIMING.trace, { kind: 'move' }))
      phases.push(at('fadeIn', offset + TIMING.crossfade + TIMING.trace, TIMING.crossfade, { kind: 'move' }))
    }
    return phases
  }

  function planDiff(diff, { reduced = false, style = 'slide' } = {}) {
    const phases = []
    let maxTime = 0

    for (const { key, prev } of diff.leaves) {
      const p = phasesForMove(prev, null, 0, reduced, style)
      phases.push(...tag(p, { key, kind: 'leave' }))
      maxTime = Math.max(maxTime, totalOf(p))
    }

    for (const { key, prev, next } of diff.moves) {
      const p = phasesForMove(prev, next, 0, reduced, style)
      phases.push(...tag(p, { key, kind: 'move' }))
      maxTime = Math.max(maxTime, totalOf(p))
    }

    for (const { key, next } of diff.enters) {
      const p = phasesForMove(null, next, 0, reduced, style)
      phases.push(...tag(p, { key, kind: 'enter' }))
      maxTime = Math.max(maxTime, totalOf(p))
    }

    return { phases, total: maxTime }
  }

  function frame(phases, t, style = 'slide') {
    const out = { opacity: 1, height: 1, trace: false, x: 0 }
    const prog = (ph) => (ph ? Math.max(0, Math.min(1, (t - ph.start) / Math.max(1, ph.end - ph.start))) : 0)
    const isActive = (ph) => (ph ? t >= ph.start && t < ph.end : false)
    const isDone = (ph) => (ph ? t >= ph.end : false)
    const find = (name) => phases.find((p) => p.name === name)
    const kind = phases.length ? phases[0].kind : null

    const firstPhase = phases[0]
    if (kind === 'enter' && t < firstPhase.start) {
      out.opacity = 0
      out.height = 0
      return out
    }
    if (kind === 'leave' && t >= (phases[phases.length - 1]?.end ?? 0)) {
      out.opacity = 0
      out.height = 0
      return out
    }

    if (style === 'slide') {
      const slide = find('slide')
      if (slide) {
        if (kind === 'leave') out.height = 1 - prog(slide)
        else out.height = prog(slide)
      }
    } else if (style === 'liftAndLand') {
      const lift = find('lift'), land = find('land')
      if (kind === 'enter') {
        out.opacity = 0
        if (isActive(land)) out.opacity = prog(land)
        else if (isDone(land)) out.opacity = 1
      } else if (kind === 'leave') {
        // A leave fades out once and stays gone: no fade back in during land (review finding, PR #1673)
        if (isActive(lift)) out.opacity = 1 - prog(lift)
        else if (isDone(lift)) out.opacity = 0
        else if (lift == null) out.opacity = isDone(land) ? 0 : 1 - prog(land)
      } else {
        if (isActive(lift)) out.opacity = 1 - prog(lift)
        else if (isDone(lift)) out.opacity = 0
        if (isActive(land)) out.opacity = prog(land)
        else if (isDone(land)) out.opacity = 1
      }
    } else if (style === 'crossfadeTrace') {
      const fadeOut = find('fadeOut'), trace = find('trace'), fadeIn = find('fadeIn')
      if (kind === 'enter') {
        out.opacity = 0
        if (isActive(fadeIn)) out.opacity = prog(fadeIn)
        else if (isDone(fadeIn)) out.opacity = 1
        if (isActive(trace)) out.trace = true
      } else if (kind === 'leave') {
        if (isActive(fadeOut)) out.opacity = 1 - prog(fadeOut)
        else if (isDone(fadeOut)) out.opacity = 0
        if (isActive(trace)) out.trace = true
      } else {
        if (isActive(fadeOut)) out.opacity = 1 - prog(fadeOut)
        else if (isDone(fadeOut)) out.opacity = 0
        if (isActive(trace)) out.trace = true
        if (isActive(fadeIn)) out.opacity = prog(fadeIn)
        else if (isDone(fadeIn)) out.opacity = 1
      }
    }

    return out
  }

  root.SectionMotion = { SPEED, BASE, TIMING, REDUCED_MOVE, diffSections, planSlide, planLiftAndLand, planCrossfadeTrace, planDiff, frame }
})(typeof globalThis !== 'undefined' ? globalThis : window)
