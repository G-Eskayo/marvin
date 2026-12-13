import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { OverallBadge } from '../src/components/HealthDashboard.jsx'

describe('OverallBadge verdict display', () => {
  it('shows healthy status with fresh copy', () => {
    const copy = { ageS: 30, stale: false }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="green"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    expect(html).toContain('All checks healthy')
    expect(html).toContain('30 s ago')
  })

  it('switches to amber when stale and healthy, uses "old" not "ago"', () => {
    const copy = { ageS: 1500, stale: true }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="green"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    expect(html).toContain('bg-amber-950')
    expect(html).toContain('verdict is')
    // Must use "25 min old", not "25 min ago"
    expect(html).toContain('25 min old')
    expect(html).not.toContain('25 min ago')
    expect(html).not.toContain('All checks healthy')
  })

  it('shows stale message when stale without age', () => {
    const copy = { ageS: null, stale: true }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="green"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    expect(html).toContain('verdict is stale')
    expect(html).toContain('sweep hasn&#x27;t run')
  })

  it('preserves red severity even when fresh', () => {
    const copy = { ageS: 20, stale: false }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="red"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    expect(html).toContain('Something is broken')
    expect(html).toContain('bg-red-950')
  })

  it('shows degraded with age in minutes', () => {
    const copy = { ageS: 300, stale: false }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="yellow"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    expect(html).toContain('Degraded')
    expect(html).toContain('5 min ago')
  })

  it('shows degraded with age in hours', () => {
    const copy = { ageS: 7200, stale: false }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="yellow"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    expect(html).toContain('Degraded')
    expect(html).toContain('2 h ago')
  })

  it('handles missing copy gracefully', () => {
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="green"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={null}
      />
    )
    expect(html).toContain('All checks healthy')
  })

  it('stale red stays red and preserves severity wording', () => {
    const copy = { ageS: 1500, stale: true }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="red"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    // Should stay red, not downgraded to amber
    expect(html).toContain('bg-red-950')
    expect(html).not.toContain('bg-amber-950')
    // Must preserve "Something is broken", not replace with generic stale message
    expect(html).toContain('Something is broken')
    expect(html).toContain('25 min old')
    expect(html).toContain('sweep hasn&#x27;t run')
    // Full text should be: "Something is broken · 25 min old · sweep hasn't run"
    expect(html).toContain('Something is broken · 25 min old · sweep hasn&#x27;t run')
  })

  it('stale yellow stays yellow and preserves degraded wording', () => {
    const copy = { ageS: 900, stale: true }
    const html = renderToStaticMarkup(
      <OverallBadge
        overall="yellow"
        generatedAt="2026-12-04T10:00:00Z"
        refreshing={false}
        onRefresh={vi.fn()}
        copy={copy}
      />
    )
    // Should stay yellow, not downgraded
    expect(html).toContain('bg-amber-950')
    // Must preserve "Degraded", not replace with generic stale message
    expect(html).toContain('Degraded')
    expect(html).toContain('15 min old')
    expect(html).toContain('sweep hasn&#x27;t run')
  })

  it('turns amber when the status file is missing (grey + stale): the sweep never ran or its output is gone', () => {
    const html = renderToStaticMarkup(
      <OverallBadge overall="grey" generatedAt={null} refreshing={false} onRefresh={vi.fn()} copy={{ ageS: null, stale: true }} />
    )
    expect(html).toContain('bg-amber-950')
    expect(html).toContain('verdict is stale')
    expect(html).not.toContain('All checks healthy')
  })
})

describe('OverallBadge + DeviceColumns regression test', () => {
  it('renders both OverallBadge and DeviceColumns together without breaking', async () => {
    const { DeviceColumns } = await import('../src/components/DeviceColumns.jsx')
    const html = renderToStaticMarkup(
      <>
        <OverallBadge
          overall="green"
          generatedAt="2026-12-04T10:00:00Z"
          refreshing={false}
          onRefresh={vi.fn()}
          copy={{ ageS: 30, stale: false }}
        />
        <DeviceColumns />
      </>
    )
    expect(html).toContain('All checks healthy')
    expect(html).toBeTruthy()
  })
})

describe('App.jsx health dot wiring: verdictAge + shownOverall for tab dots', () => {
  it('health dot uses verdictAge and shownOverall to calculate both color and tooltip (feature #836 + #899 merged)', () => {
    // Simulates the App.jsx logic from lines 143-158: the health tab dot uses verdictAge and shownOverall
    // to decide both the displayed color and the tooltip text. This test verifies that the logic
    // from both features (prKeyTarget from #836, verdictAge/shownOverall from #899) coexist correctly.

    const copy = { ageS: 300, stale: false }
    const { stale, ago, old } = verdictAge(copy)
    const displayColor = shownOverall('green', copy)

    // Fresh copy should not be stale, should use 'ago' for the tooltip, and show green
    expect(stale).toBe(false)
    expect(ago).toBe('5 min ago')
    expect(displayColor).toBe('green')
  })

  it('stale green shows amber instead, with "old" formatting for tooltip', () => {
    // When stale and healthy, shows amber; the UI uses "old" not "ago"
    const copy = { ageS: 1200, stale: true }
    const { stale, ago, old } = verdictAge(copy)
    const displayColor = shownOverall('green', copy)

    expect(stale).toBe(true)
    expect(ago).toBe('20 min ago')
    expect(old).toBe('20 min old')
    expect(displayColor).toBe('yellow') // amber in Tailwind
  })

  it('missing health file (grey + stale) shows amber', () => {
    // AC2 from code review: a missing health-status.json reads as grey + stale and must show amber
    const copy = { ageS: null, stale: true }
    const displayColor = shownOverall('grey', copy)
    expect(displayColor).toBe('yellow') // amber
  })

  it('stale red keeps red severity, not amber', () => {
    // Stale red/yellow preserve their severity, not overridden to amber
    const copy = { ageS: 1500, stale: true }
    const displayColor = shownOverall('red', copy)
    expect(displayColor).toBe('red')
  })
})
