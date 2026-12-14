// Workshop deny motion (marvin#1738): the choreography only, no DOM. A denied PR goes back for rework: it leaves its row
// in "Your move" and arrives under "MARVIN is on it". Two ways to leave, three ways to arrive (the #1655 section moves):
//   - Return sweep: the merge motion (#757/#838, dashboard/src/lib/merge_motion.js) in reverse. An amber fill crosses
//     the card right to left with the closing sweep a third of a card behind, then the gap closes.
//   - Rewind: the row's stage bar empties right to left back to the start, then the card fades and the gap closes.
//   - Arrival: Slide, Lift and Land, or Crossfade with Trace, starting the moment the card has gone (one trip, no pause).
// Every animation is a list of named phases ({ name, row, start, end } in ms), and frame() says what a row looks like at
// any time t, so the page's live play, its scrubber and the recorder all show the same thing. Tests:
// dashboard/test/deny_motion.test.js.
//
// A classic script, not a module, so the mock-up opens straight from Finder (file://). It sets globalThis.DenyMotion.
(function (root) {
  'use strict'

  // The merge motion's pace (merge_motion.js: round 1 timings, slowed 1.3x, then 0.8x of that), so deny and merge read
  // as one family. The section moves are #1655's, at the same pace.
  const SPEED = 1.3 * 0.8
  const BASE = {
    sweep: 560, // the fill crosses the card (and the closing sweep, at the same speed, a third behind)
    close: 380, // the rows below close up
    gapOpen: 320, // a space opens where the row belongs
    fade: 220, // a fade out or in
    slide: 320, // #1655 Slide
    lift: 400, // #1655 Lift and Land: the drop
    stackClose: 280, // #1655 Lift and Land: the space opening under it
    crossfade: 240, // #1655 Crossfade with Trace: the fade in
    trace: 160 // #1655 Crossfade with Trace: the outline
  }
  const TIMING = Object.fromEntries(Object.entries(BASE).map(([k, v]) => [k, Math.round(v * SPEED)]))
  const REDUCED_MOVE = 200 // Reduce Motion's short move, as the owner chose it for merging
  const LAG = 1 / 3 // the closing sweep follows the fill by a third of the card
  const LIFT_PX = 28 // Lift and Land: how far above its place the row starts its drop
  const LABEL_IN = 120 // the "Sent back" words fade in this fast
  const LABEL = '↩ Sent back'
  // The Workshop's own amber (Tailwind amber-500 for the stage bar's "stalled", amber-400 for "Your move"'s words).
  const AMBER = { core: '#f59e0b', text: '#fbbf24', halo: 'rgba(251, 191, 36, 0.55)' }
  const OPTIONS = ['returnSweep', 'rewind']
  const ARRIVALS = ['slide', 'liftAndLand', 'crossfadeTrace']

  const at = (name, row, start, duration) => ({ name, row, start, end: start + duration })
  const totalOf = (phases) => (phases.length ? Math.max(...phases.map((p) => p.end)) : 0)

  function leave(option, reduced) {
    if (reduced) {
      const fade = at('fade', 'leave', 0, TIMING.fade)
      return { phases: [fade, at('close', 'leave', fade.end, REDUCED_MOVE)], gone: fade.end }
    }
    if (option === 'returnSweep') {
      const S = TIMING.sweep, lag = Math.round(S * LAG)
      const fill = at('fill', 'leave', 0, S), clear = at('clear', 'leave', lag, S)
      return { phases: [fill, clear, at('close', 'leave', clear.end, TIMING.close)], gone: clear.end }
    }
    const unwind = at('unwind', 'leave', 0, TIMING.sweep), fade = at('fade', 'leave', unwind.end, TIMING.fade)
    return { phases: [unwind, fade, at('close', 'leave', fade.end, TIMING.close)], gone: fade.end }
  }

  function arrive(arrival, reduced, from) {
    if (reduced) {
      const gap = at('gapOpen', 'arrive', from, REDUCED_MOVE)
      return [gap, at('fadeIn', 'arrive', gap.end, TIMING.fade)]
    }
    if (arrival === 'slide') return [at('slide', 'arrive', from, TIMING.slide)]
    if (arrival === 'liftAndLand') {
      const gap = at('gapOpen', 'arrive', from, TIMING.stackClose)
      return [gap, at('land', 'arrive', gap.end, TIMING.lift)]
    }
    const trace = at('trace', 'arrive', from, TIMING.trace)
    return [trace, at('fadeIn', 'arrive', trace.end, TIMING.crossfade)]
  }

  // The whole deny: the row leaving, then (from the moment it has gone) the row arriving. `gone` is that moment.
  function planDeny({ option = 'returnSweep', arrival = 'slide', reduced = false } = {}) {
    if (!OPTIONS.includes(option)) throw new Error(`planDeny: unknown option "${option}"`)
    if (!ARRIVALS.includes(arrival)) throw new Error(`planDeny: unknown arrival "${arrival}"`)
    const out = leave(option, reduced)
    const phases = out.phases.concat(arrive(arrival, reduced, out.gone))
    return { option, arrival, reduced, direction: 'rtl', gone: out.gone, phases, total: totalOf(phases) }
  }

  // ---------- frame: what a row looks like at time t ----------
  const clamp = (x) => Math.max(0, Math.min(1, x))
  const easeInOut = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2)
  // A spring with no bounce (critically damped), normalised to end exactly at 1, as the merge motion's gap closes.
  const SPRING_K = 7
  const springEase = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : (1 - (1 + SPRING_K * x) * Math.exp(-SPRING_K * x)) / (1 - (1 + SPRING_K) * Math.exp(-SPRING_K)))
  const prog = (ph, t) => (ph ? clamp((t - ph.start) / Math.max(1, ph.end - ph.start)) : 0)
  const active = (ph, t) => !!ph && t >= ph.start && t < ph.end

  // The band's two edges in the merge motion's own terms (percent from where the sweep starts): one eased trip from the
  // fill's start to the closing sweep's end, so the band stays a third of the card wide all the way across.
  function edges(lead, trail, t) {
    const p = prog({ start: lead.start, end: trail.end }, t)
    if (p >= 1) return [100, 100]
    const w = 100 * LAG, x = (100 + w) * easeInOut(p)
    return [Math.max(0, x - w), Math.min(100, x)]
  }

  // { lo, hi }: the part of the card showing (percent of its width, from the left); band: { lo, hi } of the amber, or
  // null; height: the row's share of its full height; opacity; label: how much of "↩ Sent back" shows (0-1); lit: how
  // many stage segments are still lit (fractional while one empties); y: px offset (Lift and Land); trace: the outline.
  function frame(phases, t, { lit = 0 } = {}) {
    const out = { lo: 0, hi: 100, band: null, height: 1, opacity: 1, label: 0, lit, y: 0, trace: false }
    if (!phases.length) return out
    const find = (name) => phases.find((p) => p.name === name)
    const first = Math.min(...phases.map((p) => p.start))
    if (phases[0].row === 'arrive') {
      if (t < first) return Object.assign(out, { height: 0, opacity: 0 })
      const slide = find('slide'), gap = find('gapOpen'), land = find('land'), trace = find('trace'), fadeIn = find('fadeIn')
      if (slide) out.height = springEase(prog(slide, t))
      if (gap) out.height = springEase(prog(gap, t))
      if (trace) {
        out.height = springEase(prog(trace, t))
        out.trace = active(trace, t)
      }
      if (land) {
        const p = prog(land, t)
        out.opacity = t < land.start ? 0 : p
        out.y = -LIFT_PX * (1 - easeInOut(p)) || 0
      }
      if (fadeIn) out.opacity = prog(fadeIn, t)
      return out
    }
    const fill = find('fill'), clear = find('clear'), unwind = find('unwind'), fade = find('fade'), close = find('close')
    const goneAt = clear ? clear.end : fade ? fade.end : close.start
    out.label = t >= goneAt ? 0 : clamp((t - first) / LABEL_IN)
    if (fill && clear) {
      // The merge motion's sweep, mirrored: it starts at the card's right-hand edge and crosses to the left.
      const [c, f] = edges(fill, clear, t)
      out.hi = 100 - c
      if (f - c > 0.05) out.band = { lo: 100 - f, hi: 100 - c }
    }
    if (unwind) out.lit = lit * (1 - easeInOut(prog(unwind, t)))
    if (fade) out.opacity = 1 - prog(fade, t)
    if (close) out.height = 1 - springEase(prog(close, t))
    return out
  }

  root.DenyMotion = { SPEED, BASE, TIMING, REDUCED_MOVE, LAG, LIFT_PX, LABEL, AMBER, OPTIONS, ARRIVALS, planDeny, frame }
})(typeof globalThis !== 'undefined' ? globalThis : window)
