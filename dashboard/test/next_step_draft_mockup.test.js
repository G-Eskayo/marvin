import { describe, it, expect } from 'vitest'
import { prStep } from '../src/lib/next_step.js'

describe('prStep: draft-mockup workflow', () => {
  const makeCtx = (ticketKey = 'G-Eskayo/marvin#100') => ({
    now: Date.now(),
    live: new Map(),
    events: new Map(),
    queued: new Map(),
    tickets: new Map()
  })

  it('a draft-mockup PR is the owner\'s move: "Approve the look"', () => {
    const pr = {
      number: 50,
      repo: 'G-Eskayo/marvin',
      ticketRef: 100,
      isDraft: true,
      mockups: ['design-01.png'],
      checks: { state: 'passing', failing: [], pending: [] },
      decisions: null
    }
    const step = prStep(pr, makeCtx())
    expect(step).toMatchObject({
      owner: 'owner',
      verb: 'Approve the look',
      section: 'yours'
    })
  })

  it('a draft-mockup PR with approved-look label awaiting build is MARVIN\'s move in build phase', () => {
    const pr = {
      number: 50,
      repo: 'G-Eskayo/marvin',
      ticketRef: 100,
      isDraft: true,
      mockups: ['design-01.png'],
      checks: { state: 'passing', failing: [], pending: [] },
      decisions: null,
      labels: ['approved-look']
    }
    const ticket = {
      repo: 'G-Eskayo/marvin',
      number: 100,
      labels: ['approved-look'],
      column: 'progress'
    }
    const ctx = makeCtx()
    ctx.live.set('G-Eskayo/marvin#100', { machine: 'mac-mini' })
    ctx.events.set('G-Eskayo/marvin#100', [{ stage: 'claimed', timestamp: new Date().toISOString() }])
    ctx.tickets.set('G-Eskayo/marvin#100', ticket)

    const step = prStep(pr, ctx)
    expect(step).toMatchObject({
      owner: 'marvin',
      section: 'marvin',
      phase: 'build'
    })
  })

  it('a draft-mockup without checks passing is not approved yet', () => {
    const pr = {
      number: 50,
      repo: 'G-Eskayo/marvin',
      ticketRef: 100,
      isDraft: true,
      mockups: ['design-01.png'],
      checks: { state: 'pending', failing: [], pending: ['test'] },
      decisions: null
    }
    const step = prStep(pr, makeCtx())
    expect(step).toMatchObject({
      owner: 'marvin',
      verb: expect.stringMatching(/running/i),
      section: 'marvin'
    })
  })

  it('a draft-mockup in queue position is next to build', () => {
    const pr = {
      number: 50,
      repo: 'G-Eskayo/marvin',
      ticketRef: 100,
      isDraft: true,
      mockups: ['design-01.png'],
      checks: { state: 'passing', failing: [], pending: [] },
      decisions: null,
      labels: ['approved-look']
    }
    const ticket = {
      repo: 'G-Eskayo/marvin',
      number: 100,
      labels: ['approved-look'],
      column: 'ready'
    }
    const ctx = makeCtx()
    ctx.tickets.set('G-Eskayo/marvin#100', ticket)
    ctx.queued.set('G-Eskayo/marvin#100', 1)

    const step = prStep(pr, ctx)
    expect(step).toMatchObject({
      owner: 'marvin',
      section: 'next'
    })
  })
})
