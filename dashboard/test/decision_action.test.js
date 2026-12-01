import { describe, it, expect } from 'vitest'
import { decisionAction, canPress } from '../src/lib/decision_action.js'

const opt = (label, built = false) => ({ label, built })
const handoff = { id: 'handoff', question: 'Hand-off into the start screen', kind: 'pick-one', required: true, options: [opt('Glide', true), opt('Dive')] }
const extras = { id: 'extras', question: 'Which extras?', kind: 'pick-any', required: true, options: [opt('Sound', true), opt('Haptic', true), opt('Confetti')] }
const tone = { id: 'tone', question: 'Card colour', kind: 'pick-one', required: false, options: [opt('Blue', true), opt('Grey')] }
const words = { id: 'words', question: 'Anything to change in the wording?', kind: 'text', required: false, options: [] }
const code = [handoff, extras, tone, words]
const unbuilt = (qs) => qs.map((q) => ({ ...q, options: q.options.map((o) => ({ ...o, built: false })) }))

describe('every answer matches what is built: one press merges', () => {
  it('untouched, the built options are the answers, and the button merges', () => {
    const s = decisionAction({ decisions: code })
    expect(s.action).toBe('merge')
    expect(s.label).toBe('Merge with these answers')
    expect(s.picks).toEqual({ handoff: ['Glide'], extras: ['Sound', 'Haptic'], tone: ['Blue'], words: '' })
  })

  it('the pre-selected answers are marked not yet sent; picking the same thing again makes it yours', () => {
    expect(decisionAction({ decisions: code }).unsent).toEqual(['handoff', 'extras', 'tone'])
    const s = decisionAction({ decisions: code, picks: { handoff: ['Glide'] } })
    expect(s.unsent).toEqual(['extras', 'tone'])
    expect(s.action).toBe('merge')
  })

  it('pick-any in a different order is still the same answer', () => {
    expect(decisionAction({ decisions: code, picks: { extras: ['Haptic', 'Sound'] } }).action).toBe('merge')
  })

  it('an optional question cleared to nothing is no answer, so it changes nothing', () => {
    expect(decisionAction({ decisions: code, picks: { tone: [] } }).action).toBe('merge')
  })

  it('an optional text question left empty does not stop the merge', () => {
    expect(decisionAction({ decisions: code, picks: { words: '' } }).action).toBe('merge')
  })
})

describe('anything different never merges', () => {
  it('one changed pick-one answer sends it back, and the reason names both answers', () => {
    const s = decisionAction({ decisions: code, picks: { handoff: ['Dive'] } })
    expect(s.action).toBe('send-back')
    expect(s.label).toBe('Send back with answers')
    expect(s.reason).toContain('Dive')
    expect(s.reason).toContain('Glide')
  })

  it('pick-any with one built option dropped differs', () => {
    expect(decisionAction({ decisions: code, picks: { extras: ['Sound'] } }).action).toBe('send-back')
  })

  it('pick-any with an extra option added differs', () => {
    expect(decisionAction({ decisions: code, picks: { extras: ['Sound', 'Haptic', 'Confetti'] } }).action).toBe('send-back')
  })

  it('an optional question answered differently from what is built differs', () => {
    expect(decisionAction({ decisions: code, picks: { tone: ['Grey'] } }).action).toBe('send-back')
  })

  it('a typed note sends it back even when every answer matches, and says which question', () => {
    const s = decisionAction({ decisions: code, notes: { tone: 'a touch darker' } })
    expect(s.action).toBe('send-back')
    expect(s.reason).toContain('Card colour')
  })

  it('a whitespace-only note is not a note', () => {
    expect(decisionAction({ decisions: code, notes: { tone: '  \n\t ' } }).action).toBe('merge')
  })

  it('a written answer to a text question goes back to MARVIN', () => {
    expect(decisionAction({ decisions: code, picks: { words: 'Say "ready", not "done"' } }).action).toBe('send-back')
    expect(decisionAction({ decisions: code, picks: { words: '   ' } }).action).toBe('merge')
  })

  it('answering a question nothing was built for sends it back (it can not match what is built)', () => {
    const later = { id: 'later', question: 'Do the iPad too?', kind: 'pick-one', required: false, options: [opt('Yes'), opt('Not now')] }
    expect(decisionAction({ decisions: [...code, later] }).action).toBe('merge')
    expect(decisionAction({ decisions: [...code, later], picks: { later: ['Not now'] } }).action).toBe('send-back')
  })

  it('a label that is not on the list is ignored, not taken as an answer', () => {
    const s = decisionAction({ decisions: code, picks: { handoff: ['Teleport'] } })
    expect(s.action).toBe('disabled')
  })
})

describe('a required decision unanswered: the button is disabled', () => {
  it('required with no built default and nothing picked: Answer 1 more', () => {
    const q = { ...handoff, options: [opt('Glide'), opt('Dive')] }
    const s = decisionAction({ decisions: [q, extras] })
    expect(s.action).toBe('disabled')
    expect(s.label).toBe('Answer 1 more')
    expect(s.missing).toEqual(['handoff'])
    expect(canPress(s)).toBe(false)
  })

  it('a required built answer cleared by hand is unanswered again', () => {
    const s = decisionAction({ decisions: code, picks: { handoff: [], extras: [] } })
    expect(s.label).toBe('Answer 2 more')
  })

  it('pick-one with two picked is not an answer', () => {
    expect(decisionAction({ decisions: code, picks: { handoff: ['Glide', 'Dive'] } }).action).toBe('disabled')
  })

  it('a required text question needs real text, not spaces', () => {
    const must = { ...words, required: true }
    expect(decisionAction({ decisions: [handoff, must], picks: { words: '  ' } }).label).toBe('Answer 1 more')
  })

  it('unanswered wins over a note: you answer before anything is sent', () => {
    const q = { ...handoff, options: [opt('Glide'), opt('Dive')] }
    expect(decisionAction({ decisions: [q, extras], notes: { extras: 'hm' } }).action).toBe('disabled')
  })

  it('all required answered, one with a choice that is not built: Send back, never disabled', () => {
    const q = { ...handoff, options: [opt('Glide'), opt('Dive')] }
    expect(decisionAction({ decisions: [q, extras], picks: { handoff: ['Dive'] } }).action).toBe('send-back')
  })
})

describe('a mock-up or plan PR is a ballot', () => {
  const ballot = unbuilt([handoff, tone])

  it('nothing is pre-selected and the required one must be picked', () => {
    const s = decisionAction({ decisions: ballot, plan: true })
    expect(s.action).toBe('disabled')
    expect(s.unsent).toEqual([])
  })

  it('answered, the button sends and never merges, even with a note', () => {
    const s = decisionAction({ decisions: ballot, plan: true, picks: { handoff: ['Dive'] }, notes: { tone: 'either is fine' } })
    expect(s.action).toBe('send')
    expect(s.label).toBe('Send answers')
  })

  it('a plan with a stray built marker still pre-selects nothing', () => {
    const s = decisionAction({ decisions: [handoff], plan: true })
    expect(s.action).toBe('disabled')
  })
})

describe('old-format PRs fall back to the two steps', () => {
  it('no built markers anywhere: Submit decisions, then Approve & merge', () => {
    const s = decisionAction({ decisions: unbuilt(code), picks: { handoff: ['Glide'], extras: ['Sound'] } })
    expect(s.action).toBe('two-step')
    expect(s.label).toBe('Submit decisions')
  })

  it('a pick-one question with two built answers is broken, so it stays two steps', () => {
    const twice = { ...handoff, options: [opt('Glide', true), opt('Dive', true)] }
    expect(decisionAction({ decisions: [twice] }).action).toBe('two-step')
  })

  it('no decisions at all is plain Approve & merge', () => {
    expect(decisionAction({ decisions: [] }).action).toBe('two-step')
    expect(decisionAction().label).toBe('Approve & merge')
    expect(decisionAction({ decisions: null }).action).toBe('two-step')
  })
})

describe('pressing twice, and a merge that fails', () => {
  it('while sending, the button is busy and a second press is refused', () => {
    const s = decisionAction({ decisions: code, status: 'sending' })
    expect(s.busy).toBe(true)
    expect(s.label).toBe('Merging…')
    expect(canPress(s)).toBe(false)
    expect(decisionAction({ decisions: code, notes: { tone: 'x' }, status: 'sending' }).label).toBe('Sending…')
  })

  it('the answers saved but the merge failed: they stay, the failure shows, and it offers the merge again', () => {
    const s = decisionAction({ decisions: code, status: 'merge-failed', failure: 'GitHub checks failed' })
    expect(s.action).toBe('merge')
    expect(s.label).toBe('Try the merge again')
    expect(s.reason).toContain('saved')
    expect(s.reason).toContain('GitHub checks failed')
    expect(s.unsent).toEqual([])
    expect(canPress(s)).toBe(true)
  })

  it('a changed answer after a failed merge is a send back, not a retry', () => {
    expect(decisionAction({ decisions: code, picks: { handoff: ['Dive'] }, status: 'merge-failed' }).action).toBe('send-back')
  })

  it('the inputs are never changed', () => {
    const picks = { extras: ['Haptic', 'Sound', 'Sound'] }
    const frozen = JSON.stringify({ code, picks })
    decisionAction({ decisions: code, picks })
    expect(JSON.stringify({ code, picks })).toBe(frozen)
  })
})

describe('built defaults: untouched choices pre-select as unsent, text defaults as empty', () => {
  it('a text question with no written answer is marked as unsent empty string', () => {
    const s = decisionAction({ decisions: code, picks: {} })
    expect(s.picks.words).toBe('')
    expect(s.action).toBe('merge')
  })

  it('a text question with a written answer differs from built empty', () => {
    const s = decisionAction({ decisions: code, picks: { words: 'Say done not ready' } })
    expect(s.action).toBe('send-back')
    expect(s.picks.words).toBe('Say done not ready')
  })

  it('built choice questions are marked unsent and must be re-ticked to send', () => {
    const s = decisionAction({ decisions: code })
    expect(s.unsent).toEqual(['handoff', 'extras', 'tone'])
    expect(s.picks).toMatchObject({ handoff: ['Glide'], extras: ['Sound', 'Haptic'], tone: ['Blue'] })
  })
})

describe('defect: built defaults pre-select even with empty picks arrays', () => {
  it('effectivePicks falls back to built even when picks[qid] is an empty array', () => {
    const eff = decisionAction({ decisions: code, picks: { handoff: [], extras: [], tone: [] } })
    expect(eff.action).toBe('merge')
    expect(eff.picks.handoff).toEqual(['Glide'])
    expect(eff.picks.extras).toEqual(['Sound', 'Haptic'])
    expect(eff.picks.tone).toEqual(['Blue'])
  })

  it('when nothing is in picks yet, unsent is populated', () => {
    const eff = decisionAction({ decisions: code, picks: {} })
    expect(eff.unsent).toEqual(['handoff', 'extras', 'tone'])
  })
})
