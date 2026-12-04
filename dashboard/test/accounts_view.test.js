import { describe, it, expect } from 'vitest'
import { accountsSummary, expiryText, daysLeft, isStale, effectiveState, demoteReason } from '../src/lib/accounts_view.js'
import { STALE_AFTER_MS } from '../src/lib/staleness.js'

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
    expect(accountsSummary(null).headline).toBe('Nothing verified yet')
    expect(accountsSummary([null, 5, { id: 1 }]).groups).toEqual([])
    expect(accountsSummary([r('a', 'm', 'expiring'), r('b', 'm', 'expiring')]).headline).toBe('2 run out soon')
  })
  it('zero rows or no working effective state shows "nothing verified" headline', () => {
    expect(accountsSummary([]).headline).toBe('Nothing verified yet')
    const stale = [r('a', 'm', 'works', { verified_at: '2026-10-01T00:00:00Z', live: true })]
    expect(accountsSummary(stale, { now: NOW }).headline).toBe('Nothing verified yet')
  })
  it('live=false demotes works to unreachable in effective state', () => {
    const rows = [r('a', 'm', 'works', { live: false, verified_at: new Date(NOW).toISOString() }), r('b', 'm', 'works', { live: true, verified_at: new Date(NOW).toISOString() })]
    const s = accountsSummary(rows, { now: NOW })
    expect(s.worst).toBe('unreachable')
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

describe('staleness', () => {
  it('isStale returns true when age > STALE_AFTER_MS or never verified', () => {
    expect(isStale(null, NOW)).toBe(true)
    expect(isStale('2026-10-30T11:50:00Z', NOW)).toBe(false)
    expect(isStale('2026-10-30T11:20:00Z', NOW)).toBe(true)
    expect(isStale('junk', NOW)).toBe(true)
  })
  it('effectiveState passes through non-works states, demotes works to unreachable if stale or live=false', () => {
    expect(effectiveState({ state: 'failed' }, NOW)).toBe('failed')
    expect(effectiveState({ state: 'works', live: true, verified_at: '2026-10-30T11:50:00Z' }, NOW)).toBe('works')
    expect(effectiveState({ state: 'works', live: false, verified_at: '2026-10-30T11:50:00Z' }, NOW)).toBe('unreachable')
    expect(effectiveState({ state: 'works', live: true, verified_at: '2026-10-30T11:20:00Z' }, NOW)).toBe('unreachable')
  })
  it('demoteReason returns empty for works or when effective=works, staleness message otherwise', () => {
    expect(demoteReason({ state: 'failed' }, NOW)).toBe('')
    expect(demoteReason({ state: 'works', live: true, verified_at: '2026-10-30T11:50:00Z' }, NOW)).toBe('')
    const demoted = demoteReason({ state: 'works', live: true, verified_at: '2026-10-30T11:20:00Z', detail: 'config ok' }, NOW)
    expect(demoted).toMatch(/last confirmed/)
  })
})
