import { describe, it, expect } from 'vitest'
import { accountsSummary, expiryText, daysLeft } from '../src/lib/accounts_view.js'

const NOW = Date.parse('2026-10-30T12:00:00Z')
const r = (id, machine, state, extra = {}) => ({ id, machine, state, label: id, ...extra })

describe('accountsSummary', () => {
  it('worst first, this machine first, not-needed folded away, headline counts', () => {
    const rows = [r('tailscale', 'mac-mini-2012', 'works'), r('github-token', 'mac-mini-2012', 'not_needed'), r('claude-login', 'mac-mini-2012', 'expiring'),
      r('github-token', 'mac-mini-1', 'works'), r('gh-login', 'mac-mini-1', 'failed'), r('x', 'macbook-pro-1', 'unreachable')]
    const s = accountsSummary(rows, { thisMachine: 'mac-mini-1' })
    expect(s.groups.map((g) => g.machine)).toEqual(['mac-mini-1', 'mac-mini-2012', 'macbook-pro-1'])
    expect(s.groups[0].rows.map((x) => x.state)).toEqual(['failed', 'works'])
    expect(s.groups[1].hidden).toBe(1)
    expect(s.headline).toBe('1 needs renewing')
    expect(s.severity).toBe('red')
  })
  it('empty, garbage and all-good inputs', () => {
    expect(accountsSummary(null).headline).toBe('Nothing checked yet')
    expect(accountsSummary([null, 5, { id: 1 }]).groups).toEqual([])
    expect(accountsSummary([r('a', 'm', 'expiring'), r('b', 'm', 'expiring')]).headline).toBe('2 run out soon')
  })
})

describe('expiryText', () => {
  it('days left, estimated, past, missing, junk', () => {
    expect(expiryText({ expires_at: '2026-11-13T07:06:00+00:00', state: 'expiring' }, NOW)).toBe('13 days left (2026-11-13)')
    expect(expiryText({ expires_at: '2027-07-13T00:00:00+00:00', estimated: true, state: 'works' }, NOW)).toMatch(/left \(about 2027-07-13\)/)
    expect(expiryText({ expires_at: '2026-10-01T00:00:00+00:00', state: 'failed' }, NOW)).toBe('expired 2026-10-01')
    expect(expiryText({ state: 'works' }, NOW)).toBe('no expiry date')
    expect(daysLeft('soon', NOW)).toBeNull()
  })
})

describe('accountsSummary — Group A truthful headline', () => {
  it('test 16: zero rows is never green or all_signed_in', () => {
    const s = accountsSummary([], { thisMachine: 'mac-mini-1' })
    expect(s.worst).not.toBe('works')
    expect(s.severity).not.toBe('green')
    expect(s.headline).not.toBe('All signed in')
  })

  it('test 17: every row unreachable is never green or all_signed_in', () => {
    const rows = [r('a', 'm1', 'unreachable'), r('b', 'm1', 'unreachable')]
    const s = accountsSummary(rows)
    expect(s.worst).toBe('unreachable')
    expect(s.severity).not.toBe('green')
    expect(s.headline).not.toBe('All signed in')
  })

  it('test 18: a status more than twice the sweep interval old is never green', () => {
    // 2 hours = 2 * 60 * 60 * 1000 ms (> 2 * 15 min = 30 min)
    const twoHoursAgo = NOW - 2 * 60 * 60 * 1000
    const rows = [r('tailscale', 'm1', 'works', { checked_at: new Date(twoHoursAgo).toISOString() })]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    expect(s.severity).not.toBe('green')
    expect(s.headline).toContain('stale')
  })

  it('test 19: a fresh status well inside the interval still says all_signed_in', () => {
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const rows = [r('tailscale', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() })]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    expect(s.headline).toBe('All signed in')
    expect(s.severity).toBe('green')
  })

  it('test 20: configured state renders grey not green and counts as unverified', () => {
    const rows = [r('ngrok', 'm1', 'configured')]
    const s = accountsSummary(rows)
    expect(s.worst).toBe('configured')
    expect(s.severity).not.toBe('green')
  })

  it('test 21: mixed unreachable and works rows still say all_signed_in', () => {
    // This guards against over-correcting: one unreachable optional row shouldn't block green for verified rows
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const rows = [
      r('a', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),
      r('b', 'm1', 'unreachable')  // e.g., an optional check that couldn't run
    ]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    // The rule: "all unverified" only fires when EVERY live row is unverified
    // With one 'works' row, this shouldn't be "all unverified"
    expect(s.headline).toBe('All signed in')
    expect(s.severity).toBe('green')
  })

  it('test 22: per-group staleness check: one fresh machine must not hide a stale one (Group B regression)', () => {
    // This is the critical defect: one fresh machine (m1) hiding staleness in another (m2)
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const twoHoursAgo = NOW - 2 * 60 * 60 * 1000
    const rows = [
      r('a', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),  // fresh
      r('b', 'm2', 'works', { checked_at: new Date(twoHoursAgo).toISOString() })       // stale
    ]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    // m1 is fresh but m2 is stale; the view should NOT be green
    expect(s.severity).not.toBe('green')
    expect(s.headline).toContain('stale')
  })

  it('test 23: per-group staleness: unparseable checked_at means stale', () => {
    // If a group has unparseable checked_at, the design says it's stale
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const rows = [
      r('a', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),  // parseable
      r('b', 'm2', 'works', { checked_at: 'invalid-time-string' })                      // unparseable
    ]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    // m2 group has unparseable timestamp; should be stale
    expect(s.severity).not.toBe('green')
    expect(s.headline).toContain('stale')
  })

  it('test 24: per-group staleness: missing checked_at entirely in a group', () => {
    // If checked_at is absent or null, can't verify freshness = stale
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const rows = [
      r('a', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),
      r('b', 'm2', 'works')  // no checked_at property
    ]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    expect(s.severity).not.toBe('green')
    expect(s.headline).toContain('stale')
  })

  it('test 25: per-group staleness: all groups fresh = green', () => {
    // Both groups fresh = should be green
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const rows = [
      r('a', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),
      r('b', 'm2', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() })
    ]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    expect(s.headline).toBe('All signed in')
    expect(s.severity).toBe('green')
  })

  it('test 26: per-group staleness: one stale group among many fresh ones is detected', () => {
    // With 3 machines, only the 3rd is stale
    const fiveMinutesAgo = NOW - 5 * 60 * 1000
    const twoHoursAgo = NOW - 2 * 60 * 60 * 1000
    const rows = [
      r('a', 'm1', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),
      r('b', 'm2', 'works', { checked_at: new Date(fiveMinutesAgo).toISOString() }),
      r('c', 'm3', 'works', { checked_at: new Date(twoHoursAgo).toISOString() })  // stale
    ]
    const s = accountsSummary(rows, { generatedAt: NOW, staleAfterMs: 30 * 60 * 1000 })
    expect(s.severity).not.toBe('green')
    expect(s.headline).toContain('stale')
  })
})
