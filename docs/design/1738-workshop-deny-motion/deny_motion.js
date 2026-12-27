// Workshop deny and section-move motion (marvin#1738), round 3 after the owner's decisions on PR 1740: two motions for
// two actions.
//   - Deny: the blue merge motion's mirror (dashboard/src/lib/merge_motion.js, index.css .mm-band). An amber fill with
//     the light bar on its leading edge crosses the card right to left, the closing sweep a third of a card behind
//     clearing the card as it goes, then the gap closes. Nothing travels or arrives anywhere.
//   - Section move (an item changing section in the Workshop, e.g. Your move to Waiting on something else): the card
//     lifts off the list (a little scale and a shadow), travels to its new place while the rows there make room (its
//     old place closes, its new place opens, over the same span), then sets down.
// Every animation is a list of named phases ({ name, row, start, end } in ms, plus how it looks), and frame() says what
// a row looks like at any time t, so the page's live play, its scrubber and the recorder all show the same thing.
// Rows: 'leave' (a card leaving where it was), 'source' (its old place closing under a travelling card), 'dest' (its
// new place opening), 'card' (the card itself on its way, drawn above the list). Tests: dashboard/test/deny_motion.test.js.
//
// A classic script, not a module, so the mock-up opens straight from Finder (file://). It sets globalThis.DenyMotion.
(function (root) {
  'use strict'

  // The merge motion's pace (dashboard/src/lib/merge_motion.js: round 1 timings slowed 1.3x, then 0.8x of that).
  const SPEED = 1.3 * 0.8
  const BASE = {
    sweep: 560, // the merge's fill crossing a card
    close: 380, // the rows below close up
    gapOpen: 320, // a space opens where a row belongs
    fade: 220, // a plain fade (Reduce Motion)
    lift: 160, // the card rises off the list
    travel: 520, // the card crosses to its new place
    setDown: 160 // the card settles into it
  }
  const TIMING = Object.fromEntries(Object.entries(BASE).map(([k, v]) => [k, Math.round(v * SPEED)]))
  const REDUCED_MOVE = 200 // Reduce Motion's short move, as the owner chose it for merging
  const LAG = 1 / 3 // the closing sweep follows the fill by a third of a card
  // The deny's whole trip across the card (fill start to closing sweep end): the merge's, or slower.
  const CROSS = { merge: TIMING.sweep + Math.round(TIMING.sweep * LAG), slower: 1200 }
  // The Workshop's amber (Tailwind amber-500, the stage bar's "stalled"), with a halo and light bar in the same
  // proportions as the merge's brand blue (index.css .mm-band).
  const AMBER = { core: '#f59e0b', halo: 'rgba(251, 191, 36, 0.6)' }
  const LIFTS = { subtle: { scale: 1.02, shadow: 0.35, rise: 2 }, pronounced: { scale: 1.05, shadow: 0.7, rise: 5 } }
  const ARC_PX = 36 // a slight arc bows this far out to the right at the middle of the trip
  const LABEL_IN = 120 // the "Sent back" words fade in this fast
  const LABEL = '↩ Sent back'
  const PACES = Object.keys(CROSS)
  const PATHS = ['straight', 'arc']
  const LABELS = ['show', 'hide']

  const at = (name, row, start, duration, extra) => Object.assign({ name, row, start, end: start + duration }, extra)
  const totalOf = (phases) => (phases.length ? Math.max(...phases.map((p) => p.end)) : 0)
  const plan = (phases, extra) => Object.assign({ phases, total: totalOf(phases) }, extra)

  function check({ pace = 'merge', lift = 'subtle', path = 'straight', label = 'show' } = {}) {
    const bad = (name, v, ok) => { if (!ok.includes(v)) throw new Error(`deny motion: unknown ${name} "${v}"`) }
    bad('pace', pace, PACES); bad('lift', lift, Object.keys(LIFTS)); bad('path', path, PATHS); bad('label', label, LABELS)
    return { pace, lift, path, label }
  }

  // Reduce Motion: a plain fade where the card was and the 0.2 s close; a move also gets a 0.2 s space at its new place
  // and a fade in there. Nothing sweeps, lifts or travels.
  function reducedPhases(label, arrives) {
    const fade = at('fade', 'leave', 0, TIMING.fade, { label })
    const phases = [fade, at('close', 'leave', fade.end, REDUCED_MOVE)]
    if (!arrives) return phases
    const open = at('gapOpen', 'dest', fade.end, REDUCED_MOVE)
    return phases.concat(open, at('appear', 'card', open.end, TIMING.fade, { look: LIFTS.subtle }))
  }

  // A deny: the merge motion mirrored. At merge pace the fill and the closing sweep are the merge's own; slower keeps
  // the third-of-a-card lag and stretches the trip to CROSS.slower.
  function planDeny(opts = {}) {
    const o = check(opts)
    const label = o.label === 'show'
    if (opts.reduced) return plan(reducedPhases(label, false), { direction: 'rtl' })
    const S = o.pace === 'merge' ? TIMING.sweep : Math.round(CROSS.slower / (1 + LAG))
    const lag = CROSS[o.pace] - S
    const fill = at('fill', 'leave', 0, S, { label }), clear = at('clear', 'leave', lag, S, { label })
    return plan([fill, clear, at('close', 'leave', clear.end, TIMING.close)], { direction: 'rtl' })
  }

  // A card changing section: lift, travel while the rows make room, set down.
  function planMove(opts = {}) {
    const o = check(opts)
    if (opts.reduced) return plan(reducedPhases(false, true))
    const look = { look: LIFTS[o.lift], arc: o.path === 'arc' }
    const lift = at('lift', 'card', 0, TIMING.lift, look)
    const travel = at('travel', 'card', lift.end, TIMING.travel, look)
    const set = at('setDown', 'card', travel.end, TIMING.setDown, look)
    return plan([lift, travel, set, at('close', 'source', travel.start, TIMING.travel), at('gapOpen', 'dest', travel.start, TIMING.travel)])
  }

  // ---------- frame: what a row looks like at time t ----------
  const clamp = (x) => Math.max(0, Math.min(1, x))
  const easeInOut = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2)
  // A spring with no bounce (critically damped), normalised to end exactly at 1, as the merge motion's gaps move.
  const K = 7
  const springEase = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : (1 - (1 + K * x) * Math.exp(-K * x)) / (1 - (1 + K) * Math.exp(-K)))
  const prog = (ph, t) => (ph ? clamp((t - ph.start) / Math.max(1, ph.end - ph.start)) : 0)

  // The band's two edges in the merge motion's own terms (percent from where the sweep starts): one eased trip from the
  // fill's start to the closing sweep's end, so the band stays a third of the card wide all the way across.
  function edges(lead, trail, t) {
    const p = prog({ start: lead.start, end: trail.end }, t)
    if (p >= 1) return [100, 100]
    const w = 100 * LAG, x = (100 + w) * easeInOut(p)
    return [Math.max(0, x - w), Math.min(100, x)]
  }

  // leave: { lo, hi (the part of the card showing, percent from the left), band: { lo, hi, lightbar } | null, opacity,
  //         height, label }
  // source / dest: { height }
  // card: { opacity, travel (0 at its old place, 1 at its new), lift (0-1), scale, shadow, rise (px), x (px), label }
  function frame(phases, t) {
    if (!phases.length) return { lo: 0, hi: 100, band: null, opacity: 1, height: 1, label: 0, travel: 0, lift: 0, scale: 1, shadow: 0, rise: 0, x: 0 }
    const find = (name) => phases.find((p) => p.name === name)
    const row = phases[0].row
    if (row === 'source') return { height: 1 - springEase(prog(find('close'), t)) }
    if (row === 'dest') {
      const open = find('gapOpen')
      return { height: t < open.start ? 0 : springEase(prog(open, t)) }
    }
    if (row === 'leave') {
      const fill = find('fill'), clear = find('clear'), fade = find('fade'), close = find('close')
      const out = { lo: 0, hi: 100, band: null, opacity: 1, height: 1 - springEase(prog(close, t)), label: 0 }
      const first = fill || fade, goneAt = clear ? clear.end : fade.end
      if (first.label && t < goneAt) out.label = clamp((t - first.start) / LABEL_IN)
      if (fill && clear) {
        // The merge's sweep, mirrored: it starts at the card's right-hand edge and crosses to the left.
        const [c, f] = edges(fill, clear, t)
        out.hi = 100 - c
        if (f - c > 0.05) out.band = { lo: 100 - f, hi: 100 - c, lightbar: 'left' }
      }
      if (fade) out.opacity = 1 - prog(fade, t)
      return out
    }
    // the card
    const lift = find('lift'), travel = find('travel'), set = find('setDown'), appear = find('appear')
    const first = phases[0], look = first.look
    const out = { opacity: 1, travel: 0, lift: 0, scale: 1, shadow: 0, rise: 0, x: 0, label: 0 }
    if (appear) {
      out.travel = 1
      out.opacity = prog(appear, t)
      out.lift = 0
    } else {
      out.lift = t < lift.end ? easeInOut(prog(lift, t)) : t < set.start ? 1 : 1 - easeInOut(prog(set, t))
      const p = prog(travel, t)
      out.travel = easeInOut(p)
      out.x = first.arc && p > 0 && p < 1 ? ARC_PX * Math.sin(Math.PI * p) : 0
    }
    out.scale = 1 + (look.scale - 1) * out.lift
    out.shadow = look.shadow * out.lift
    out.rise = look.rise * out.lift
    return out
  }

  root.DenyMotion = { SPEED, BASE, TIMING, REDUCED_MOVE, LAG, CROSS, AMBER, LIFTS, ARC_PX, LABEL, PACES, PATHS, LABELS,
    planDeny, planMove, frame }
})(typeof globalThis !== 'undefined' ? globalThis : window)
