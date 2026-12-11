// Workshop section transitions (marvin#1655): choreography only, no DOM. Every animation is a list of named phases
// ({ name, start, end } in ms), so the prototype plays them, the recorder seeks them frame by frame, and the tests
// check the order. Three options: planSlide (sections slide in place), planLiftAndLand (lifting out and re-landing),
// planCrossfadeTrace (crossfading with ghosted traces). A section is { key, name, collapsed?, items: [] }.
// No DOM here: frame() calculates what a section looks like at time t, and diff() says which items moved or entered or left.

// Timings from merge_motion (marvin#838), adapted for section transitions.
export const SPEED = 1.3 * 0.8
export const BASE = {
  slide: 320, // a section slides into or out of place
  lift: 400, // a section lifts out or back in
  stackClose: 280, // sections below rise up or fall
  crossfade: 240, // sections fade in or out in the crossfade
  trace: 160, // the ghost outline
  gap: 240 // Reduce Motion: opening/closing space
}
export const TIMING = Object.fromEntries(Object.entries(BASE).map(([k, v]) => [k, Math.round(v * SPEED)]))
export const REDUCED_MOVE = 200

const at = (name, start, duration, extra) => Object.assign({ name, start, end: start + duration }, extra)
const totalOf = (phases) => (phases.length ? Math.max(...phases.map((p) => p.end)) : 0)
const shift = (phases, by) => phases.map((p) => Object.assign({}, p, { start: p.start + by, end: p.end + by }))
const tag = (phases, extra) => phases.map((p) => Object.assign({}, p, extra))

// Diff: which items moved, entered or left. prevFrame and nextFrame are { key → section } maps.
// excludeKeys: set of keys whose positions are locked (e.g. in-merge cards).
export function diffSections(prevFrame, nextFrame, { excludeKeys = new Set() } = {}) {
  const moves = [], enters = [], leaves = []
  const nextKeys = new Set(Object.keys(nextFrame))
  const prevKeys = new Set(Object.keys(prevFrame))

  // Items that stayed or moved.
  for (const key of prevKeys) {
    if (excludeKeys.has(key)) continue
    if (nextKeys.has(key)) {
      const prev = prevFrame[key], next = nextFrame[key]
      if (prev.section !== next.section || prev.collapsed !== next.collapsed) {
        moves.push({ key, prev, next })
      }
    } else {
      leaves.push({ key, prev: prevFrame[key] })
    }
  }

  // Items that came in.
  for (const key of nextKeys) {
    if (!prevKeys.has(key)) enters.push({ key, next: nextFrame[key] })
  }

  return { moves, enters, leaves }
}

// Slide: sections slide up/down in place. Each move gets a slide phase per item in it.
export function planSlide({ reduced = false } = {}) {
  return { name: 'slide', direction: 'vertical', reduced }
}

// LiftAndLand: the section lifts out, others rise/fall into place, then it lands back.
export function planLiftAndLand({ reduced = false } = {}) {
  return { name: 'liftAndLand', direction: 'lift', reduced }
}

// CrossfadeTrace: sections crossfade with ghost outlines showing the destination.
export function planCrossfadeTrace({ reduced = false } = {}) {
  return { name: 'crossfadeTrace', direction: 'fade', reduced }
}

// Build a phase list for one section's move from prev to next. `at` is the offset in ms.
function phasesForMove(prev, next, offset, reduced, style) {
  const phases = []
  if (reduced) {
    // Reduce Motion: a 0.2 s move (name matches the style so frame() can find it).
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
    // Slide: the section slides from prev height to next height.
    phases.push(at('slide', offset, TIMING.slide, { kind: 'move', prev, next }))
  } else if (style === 'liftAndLand') {
    // Lift: the section lifts out, others move, it lands back.
    phases.push(at('lift', offset, TIMING.lift, { kind: 'move' }))
    phases.push(at('stack', offset + TIMING.lift, TIMING.stackClose, { kind: 'move' }))
    phases.push(at('land', offset + TIMING.lift + TIMING.stackClose, TIMING.lift, { kind: 'move' }))
  } else if (style === 'crossfadeTrace') {
    // Crossfade: the section fades out, trace shows destination, fades in.
    phases.push(at('fadeOut', offset, TIMING.crossfade, { kind: 'move' }))
    phases.push(at('trace', offset + TIMING.crossfade, TIMING.trace, { kind: 'move' }))
    phases.push(at('fadeIn', offset + TIMING.crossfade + TIMING.trace, TIMING.crossfade, { kind: 'move' }))
  }
  return phases
}

// Build phase lists for a diff's moves, enters and leaves. All at once, as parallelized as possible.
// Leaves, moves and enters all start at the same time (at time 0), not sequentially.
export function planDiff(diff, { reduced = false, style = 'slide' } = {}) {
  const phases = []
  let maxTime = 0

  // Leaves, moves and enters all run in parallel, so each starts at 0 and they all end at different times.
  // maxTime tracks the longest one so we know the total duration.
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

// Frame: what a section looks like at time t. Phases are the plan from planDiff + a style.
// Before the first phase, before it enters, it's invisible (opacity 0, height 0).
export function frame(phases, t, style = 'slide') {
  const out = { opacity: 1, height: 1, trace: false, x: 0 }
  const prog = (ph) => (ph ? Math.max(0, Math.min(1, (t - ph.start) / Math.max(1, ph.end - ph.start))) : 0)
  const isActive = (ph) => (ph ? t >= ph.start && t < ph.end : false)
  const isDone = (ph) => (ph ? t >= ph.end : false)
  const find = (name) => phases.find((p) => p.name === name)
  const kind = phases.length ? phases[0].kind : null

  // Before an enter starts, it's not visible. After a leave ends, it's not visible.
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
