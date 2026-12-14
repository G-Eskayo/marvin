// Workshop deny and section-move motion (marvin#1738), round 2 after the owner's comment on PR 1740: "the card for
// moving would lift up and move down to move position, and the fade out from right to left is for the deny".
//   - Deny fade: the card's opacity wipes away from its right edge to its left (a soft gradient edge, no solid band),
//     then the gap closes.
//   - Section move: the card lifts off the list (a little scale and a shadow), travels to its new place while the rows
//     there make room (its old place closes, its new place opens, over the same span), then sets down.
//   - A deny is one of two sequences, for the owner to pick: lift and travel to "MARVIN is on it" with no fade
//     (travelOnly; the fade is then only for a PR that leaves the page), or fade out, then set down in the new place
//     without travelling (fadeThenLand).
// Every animation is a list of named phases ({ name, row, start, end } in ms, plus how it looks), and frame() says what
// a row looks like at any time t, so the page's live play, its scrubber and the recorder all show the same thing.
// Rows: 'leave' (the card fading where it was), 'source' (its old place closing under a travelling card), 'dest' (its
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
  const LAG = 1 / 3 // the merge's closing sweep follows its fill by a third of a card
  // The deny fade's length: the merge's whole trip across a card (fill plus the trailing third), or slower.
  const FADE = { merge: TIMING.sweep + Math.round(TIMING.sweep * LAG), slower: 1200 }
  const FEATHER = 30 // the fade's soft edge, as percent of the card's width
  const LIFTS = { subtle: { scale: 1.02, shadow: 0.35, rise: 2 }, pronounced: { scale: 1.05, shadow: 0.7, rise: 5 } }
  const ARC_PX = 36 // a slight arc bows this far out to the right at the middle of the trip
  const LABEL_IN = 120 // the "Sent back" words fade in this fast
  const LABEL = '↩ Sent back'
  const SEQUENCES = ['travelOnly', 'fadeThenLand']
  const PACES = Object.keys(FADE)
  const PATHS = ['straight', 'arc']
  const LABELS = ['show', 'hide']

  const at = (name, row, start, duration, extra) => Object.assign({ name, row, start, end: start + duration }, extra)
  const totalOf = (phases) => (phases.length ? Math.max(...phases.map((p) => p.end)) : 0)
  const plan = (phases, extra) => Object.assign({ phases, total: totalOf(phases) }, extra)

  function check({ sequence = 'travelOnly', pace = 'merge', lift = 'subtle', path = 'straight', label = 'show' } = {}) {
    const bad = (name, v, ok) => { if (!ok.includes(v)) throw new Error(`deny motion: unknown ${name} "${v}"`) }
    bad('sequence', sequence, SEQUENCES); bad('pace', pace, PACES); bad('lift', lift, Object.keys(LIFTS))
    bad('path', path, PATHS); bad('label', label, LABELS)
    return { sequence, pace, lift, path, label }
  }

  // Reduce Motion, whatever was picked: a plain fade where it was, the 0.2 s close, a 0.2 s space at its new place (if
  // it has one) and a fade in there. Nothing wipes, lifts or travels.
  function reducedPhases(o, arrives) {
    const fade = at('fade', 'leave', 0, TIMING.fade, { wipe: false, label: o.label === 'show' })
    const phases = [fade, at('close', 'leave', fade.end, REDUCED_MOVE)]
    if (!arrives) return phases
    const open = at('gapOpen', 'dest', fade.end, REDUCED_MOVE)
    return phases.concat(open, at('appear', 'card', open.end, TIMING.fade, { fixed: true, look: LIFTS.subtle, flat: true }))
  }

  // A PR leaving the page (and a deny, under fadeThenLand): the right-to-left fade, then the gap closes.
  function planLeave(opts = {}) {
    const o = check(opts)
    if (opts.reduced) return plan(reducedPhases(o, false))
    const fade = at('fade', 'leave', 0, FADE[o.pace], { wipe: true, label: o.label === 'show' })
    return plan([fade, at('close', 'leave', fade.end, TIMING.close)])
  }

  // A card changing section: lift, travel while the rows make room, set down.
  function planMove(opts = {}) {
    const o = check(opts)
    if (opts.reduced) return plan(reducedPhases(o, true))
    const look = { look: LIFTS[o.lift], arc: o.path === 'arc', label: !!opts.sentBack && o.label === 'show' }
    const lift = at('lift', 'card', 0, TIMING.lift, look)
    const travel = at('travel', 'card', lift.end, TIMING.travel, look)
    const set = at('setDown', 'card', travel.end, TIMING.setDown, look)
    return plan([lift, travel, set, at('close', 'source', travel.start, TIMING.travel), at('gapOpen', 'dest', travel.start, TIMING.travel)])
  }

  function planDeny(opts = {}) {
    const o = check(opts)
    if (opts.reduced) return plan(reducedPhases(o, true), o)
    if (o.sequence === 'travelOnly') return plan(planMove(Object.assign({}, opts, { sentBack: true })).phases, o)
    const leave = planLeave(opts).phases
    const gone = leave[0].end
    const look = { look: LIFTS[o.lift], fixed: true }
    const appear = at('appear', 'card', gone, TIMING.gapOpen, look)
    return plan(leave.concat(at('gapOpen', 'dest', gone, TIMING.gapOpen), appear, at('setDown', 'card', appear.end, TIMING.setDown, look)), o)
  }

  // ---------- frame: what a row looks like at time t ----------
  const clamp = (x) => Math.max(0, Math.min(1, x))
  const easeInOut = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2)
  // A spring with no bounce (critically damped), normalised to end exactly at 1, as the merge motion's gaps move.
  const K = 7
  const springEase = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : (1 - (1 + K * x) * Math.exp(-K * x)) / (1 - (1 + K) * Math.exp(-K)))
  const prog = (ph, t) => (ph ? clamp((t - ph.start) / Math.max(1, ph.end - ph.start)) : 0)

  // How opaque the fading card is at x (percent of its width from the left): 1 left of the soft edge, 0 right of it.
  function alphaAt(f, x) {
    const wipe = f.mask ? clamp((f.mask.edge - x) / f.mask.feather) : 1
    return wipe * f.opacity
  }

  // leave: { opacity, mask: { edge, feather } | null, height, label }
  // source / dest: { height }
  // card: { opacity, travel (0 at its old place, 1 at its new), lift (0-1), scale, shadow, rise (px), x (px), label }
  function frame(phases, t) {
    if (!phases.length) return { opacity: 1, mask: null, height: 1, label: 0, travel: 0, lift: 0, scale: 1, shadow: 0, rise: 0, x: 0 }
    const find = (name) => phases.find((p) => p.name === name)
    const row = phases[0].row
    if (row === 'source') return { height: 1 - springEase(prog(find('close'), t)) }
    if (row === 'dest') {
      const open = find('gapOpen')
      return { height: t < open.start ? 0 : springEase(prog(open, t)) }
    }
    if (row === 'leave') {
      const fade = find('fade'), close = find('close')
      const out = { opacity: 1, mask: null, height: 1 - springEase(prog(close, t)), label: 0 }
      if (fade.wipe) out.mask = { edge: (100 + FEATHER) * (1 - easeInOut(prog(fade, t))), feather: FEATHER }
      else out.opacity = 1 - prog(fade, t)
      if (fade.label && t < fade.end) out.label = clamp((t - fade.start) / LABEL_IN)
      return out
    }
    // the card
    const lift = find('lift'), travel = find('travel'), set = find('setDown'), appear = find('appear')
    const first = phases[0], look = first.look
    const out = { opacity: 1, travel: 0, lift: 0, scale: 1, shadow: 0, rise: 0, x: 0, label: 0 }
    if (appear) {
      out.travel = 1
      out.opacity = prog(appear, t)
      out.lift = appear.flat ? 0 : t < (set ? set.start : appear.end) ? 1 : 1 - easeInOut(prog(set, t))
    } else {
      out.lift = t < lift.end ? easeInOut(prog(lift, t)) : t < set.start ? 1 : 1 - easeInOut(prog(set, t))
      const p = prog(travel, t)
      out.travel = easeInOut(p)
      out.x = first.arc && p > 0 && p < 1 ? ARC_PX * Math.sin(Math.PI * p) : 0
      if (first.label && t < set.end) out.label = clamp((t - lift.start) / LABEL_IN)
    }
    out.scale = 1 + (look.scale - 1) * out.lift
    out.shadow = look.shadow * out.lift
    out.rise = look.rise * out.lift
    return out
  }

  root.DenyMotion = { SPEED, BASE, TIMING, REDUCED_MOVE, LAG, FADE, FEATHER, LIFTS, ARC_PX, LABEL, SEQUENCES, PACES, PATHS, LABELS,
    planLeave, planMove, planDeny, frame, alphaAt }
})(typeof globalThis !== 'undefined' ? globalThis : window)
