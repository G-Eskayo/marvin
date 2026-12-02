import { describe, it, expect } from 'vitest'
import { describePrState, isSingleChoice } from '../src/lib/prState.js'

describe('decisions-drive state (marvin#924)', () => {
  it('new-format PRs with unanswered decisions stay in decisions-pending until the wiring lands', () => {
    const pr = {
      decisions: {
        present: true,
        plan: false,
        questions: [
          {
            id: 'dance',
            question: 'Which dance?',
            kind: 'single',
            required: true,
            options: [
              { label: 'Waltz', built: false },
              { label: 'Tango (built here)', built: true }
            ]
          }
        ],
        problems: [],
        pending: ['dance']
      },
      checks: { state: 'passing' }
    }
    const state = describePrState(pr)
    expect(state.kind).toBe('decisions-pending')
    expect(state.approve).toBe('disabled')
  })

  it('plan PRs are gated until one-button merge wiring lands', () => {
    const pr = {
      decisions: {
        present: true,
        plan: true,
        questions: [
          {
            id: 'dance',
            question: 'Which dance?',
            kind: 'single',
            required: true,
            options: [
              { label: 'Waltz', built: false },
              { label: 'Tango', built: false }
            ]
          }
        ],
        problems: [],
        pending: []
      },
      checks: { state: 'passing' }
    }
    const state = describePrState(pr)
    expect(state.kind).not.toBe('decisions-drive')
  })

  it('new-format PRs ready to approve show "ready" state', () => {
    const pr = {
      decisions: {
        present: true,
        plan: false,
        questions: [
          {
            id: 'option',
            question: 'Pick one',
            kind: 'single',
            required: true,
            options: [
              { label: 'Option A (built here)', built: true },
              { label: 'Option B', built: false }
            ]
          }
        ],
        problems: [],
        pending: []
      },
      checks: { state: 'passing' }
    }
    const state = describePrState(pr)
    expect(state.kind).toBe('ready')
    expect(state.approve).toBe('enabled')
  })

  it('falls back to two-step for old-format decisions without built marks', () => {
    const pr = {
      decisions: {
        present: true,
        plan: false,
        questions: [
          {
            id: 'dance',
            question: 'Which dance?',
            kind: 'single',
            required: true,
            options: [
              { label: 'Waltz', built: false },
              { label: 'Tango', built: false }
            ]
          }
        ],
        problems: [],
        pending: []
      },
      checks: { state: 'passing' }
    }
    const state = describePrState(pr)
    expect(state.kind).not.toBe('decisions-drive')
  })

  it('rejects decisions with broken double-built marks on single choice', () => {
    const pr = {
      decisions: {
        present: true,
        plan: false,
        questions: [
          {
            id: 'dance',
            question: 'Which dance?',
            kind: 'single',
            required: true,
            options: [
              { label: 'Waltz (built here)', built: true },
              { label: 'Tango (built here)', built: true }
            ]
          }
        ],
        problems: [],
        pending: []
      },
      checks: { state: 'passing' }
    }
    const state = describePrState(pr)
    expect(state.kind).not.toBe('decisions-drive')
  })

  it('rejects decisions with broken double-built marks on pick-one (single-choice) questions', () => {
    const pr = {
      decisions: {
        present: true,
        plan: false,
        questions: [
          {
            id: 'option',
            question: 'Pick one',
            kind: 'pick-one',
            required: true,
            options: [
              { label: 'A (built here)', built: true },
              { label: 'B (built here)', built: true }
            ]
          }
        ],
        problems: [],
        pending: []
      },
      checks: { state: 'passing' }
    }
    const state = describePrState(pr)
    expect(state.kind).not.toBe('decisions-drive')
    expect(state.kind).toBe('ready')
  })
})

describe('shared predicate: isSingleChoice', () => {
  it('identifies both "single" and "pick-one" as single-choice questions', () => {
    expect(isSingleChoice({ kind: 'single' })).toBe(true)
    expect(isSingleChoice({ kind: 'pick-one' })).toBe(true)
    expect(isSingleChoice({ kind: 'multi' })).toBe(false)
    expect(isSingleChoice({ kind: 'pick-any' })).toBe(false)
    expect(isSingleChoice({ kind: 'text' })).toBe(false)
  })
})
