import { describe, it, expect } from 'vitest'
import { ticketStep } from '../src/lib/next_step.js'

const ticket = (over = {}) => ({
  number: 1,
  title: 'Some ticket',
  repo: 'o/r',
  labels: [],
  reason: '',
  column: 'backlog',
  createdAt: '2026-10-01T00:00:00Z',
  updatedAt: '2026-10-01T00:00:00Z',
  ...over
})

describe('ticketStep', () => {
  it('shows "Waits for" when ticket is in blocked column with overlap wait (test 17)', () => {
    const t = ticket({
      labels: [],
      column: 'blocked',
      reason: 'Waits for open-pr #100 to finish (overlap in lib/a.py, lib/b.py)'
    })
    const step = ticketStep(t)
    expect(step.section).toBe('waiting')
    expect(step.owner).toBe('nobody')
    expect(step.verb).toContain('Waits for')
  })

  it('handles ready-for-agent normally', () => {
    const t = ticket({ labels: ['ready-for-agent'], column: 'ready' })
    const step = ticketStep(t)
    expect(step.section).toBe('next')
    expect(step.owner).toBe('marvin')
  })

  it('blocked by dependency stays in blocked/waiting', () => {
    const t = ticket({ column: 'blocked', reason: 'Blocked by #7, still open' })
    const step = ticketStep(t)
    expect(step.section).toBe('waiting')
    expect(step.owner).toBe('nobody')
  })
})
