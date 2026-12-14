import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { pageView, pageSegments, pagerKeyAction, PAGE_SIZE } from '../src/lib/pager.js'
import Pager from '../src/components/Pager.jsx'

// #1766 (owner, 2026-12-14): long Workshop lists page 10 at a time with a <<< segments 3/5 >>> pager on top.
// These try to break it: shrinking lists, anchors that vanish, 0/10/11/300 items, keys typed into a filter box.
const items = (n) => Array.from({ length: n }, (_, i) => ({ key: `k${i + 1}` }))
const keys = (v) => v.rows.map((r) => r.key)

describe('pageView: which 10 rows a page shows', () => {
  it('47 items: 5 pages of 10, the last with 7', () => {
    expect(PAGE_SIZE).toBe(10)
    const first = pageView(items(47), {})
    expect(first).toMatchObject({ page: 0, pages: 5, start: 1, end: 10, total: 47 })
    expect(keys(first)).toEqual(items(10).map((i) => i.key))
    const last = pageView(items(47), { page: 4 })
    expect(last).toMatchObject({ page: 4, start: 41, end: 47 })
    expect(last.rows).toHaveLength(7)
  })

  it('0, 10 and 11 items: one page, one page, two pages', () => {
    expect(pageView([], {})).toMatchObject({ page: 0, pages: 1, start: 0, end: 0, total: 0 })
    expect(pageView(items(10), {}).pages).toBe(1)
    expect(pageView(items(11), {}).pages).toBe(2)
  })

  it('the list shrinks from 21 to 9 while on page 3: the last valid page, never an empty one', () => {
    const v = pageView(items(9), { page: 2 })
    expect(v.page).toBe(0)
    expect(v.rows).toHaveLength(9)
  })

  it('junk pages (negative, fractional, text, huge) clamp into range', () => {
    for (const page of [-3, 1.7, 'x', null, undefined, NaN, 1e9]) {
      const v = pageView(items(47), { page })
      expect(v.page).toBeGreaterThanOrEqual(0)
      expect(v.page).toBeLessThanOrEqual(4)
      expect(v.rows.length).toBeGreaterThan(0)
    }
    expect(pageView(items(47), { page: 1.7 }).page).toBe(1)
  })

  it('new items arriving above do not move you: the page follows its anchor row', () => {
    // You were on page 3 (rows k21..k30), anchored on k21. Five new items arrive at the top.
    const grown = [...Array.from({ length: 5 }, (_, i) => ({ key: `new${i}` })), ...items(47)]
    const v = pageView(grown, { page: 2, anchor: 'k21' })
    expect(keys(v)).toContain('k21')
  })

  it('an anchor that is gone (merged or closed) falls back to the saved page, clamped', () => {
    const v = pageView(items(47), { page: 3, anchor: 'gone' })
    expect(v.page).toBe(3)
  })
})

describe('pageSegments: one segment per page, collapsing past 12', () => {
  it('up to 12 pages: every page', () => {
    expect(pageSegments(2, 5)).toEqual([0, 1, 2, 3, 4])
    expect(pageSegments(0, 12)).toHaveLength(12)
  })

  it('300 items (30 pages): first, last, 5 around the current one, … in the gaps', () => {
    expect(pageSegments(14, 30)).toEqual([0, '…', 12, 13, 14, 15, 16, '…', 29])
    expect(pageSegments(0, 30)).toEqual([0, 1, 2, '…', 29])
    expect(pageSegments(29, 30)).toEqual([0, '…', 27, 28, 29])
    expect(pageSegments(3, 30)).toEqual([0, 1, 2, 3, 4, 5, '…', 29])
  })

  it('never lists a page twice or out of range', () => {
    for (let pages = 1; pages <= 40; pages++) for (let p = 0; p < pages; p++) {
      const nums = pageSegments(p, pages).filter((s) => s !== '…')
      expect(new Set(nums).size).toBe(nums.length)
      expect(nums.every((n) => n >= 0 && n < pages)).toBe(true)
      expect(nums).toContain(p)
    }
  })
})

describe('pagerKeyAction: arrows page, but never while typing', () => {
  it('← → Home End', () => {
    expect(pagerKeyAction({ key: 'ArrowLeft' })).toBe('prev')
    expect(pagerKeyAction({ key: 'ArrowRight' })).toBe('next')
    expect(pagerKeyAction({ key: 'Home' })).toBe('first')
    expect(pagerKeyAction({ key: 'End' })).toBe('last')
    expect(pagerKeyAction({ key: 'a' })).toBe(null)
  })

  it('typing in a filter box, or with a modifier held, does nothing', () => {
    expect(pagerKeyAction({ key: 'ArrowRight' }, { typing: true })).toBe(null)
    expect(pagerKeyAction({ key: 'ArrowRight', metaKey: true })).toBe(null)
    expect(pagerKeyAction({ key: 'ArrowLeft', altKey: true })).toBe(null)
  })
})

describe('<Pager>: the strip on top of a list', () => {
  const html = (n, state = {}) => renderToStaticMarkup(
    <Pager id="marvin" list={items(n)} state={state} onChange={() => {}} label="MARVIN is on it">
      {(rows) => rows.map((r) => <div key={r.key} data-testid="row" data-key={r.key} />)}
    </Pager>)

  it('47 items: the strip comes before the rows and reads 21–30 of 47, <<<, 3/5, >>>', () => {
    const h = html(47, { page: 2 })
    expect(h.indexOf('data-testid="pager"')).toBeGreaterThanOrEqual(0)
    expect(h.indexOf('data-testid="pager"')).toBeLessThan(h.indexOf('data-testid="row"'))
    expect(h).toContain('21–30 of 47')
    expect(h).toContain('3/5')
    expect(h).toContain('&lt;&lt;&lt;')
    expect(h).toContain('&gt;&gt;&gt;')
    expect((h.match(/data-testid="row"/g) || []).length).toBe(10)
  })

  it('the current page is marked for screen readers, not by colour alone', () => {
    const h = html(47, { page: 2 })
    expect((h.match(/aria-current="page"/g) || []).length).toBe(1)
    expect(h).toContain('aria-label="Page 3, current"')
  })

  it('first page: <<< is disabled; last page: >>> is disabled', () => {
    expect(html(47, { page: 0 })).toMatch(/aria-label="Previous page"[^>]*disabled/)
    expect(html(47, { page: 4 })).toMatch(/aria-label="Next page"[^>]*disabled/)
  })

  it('10 items or fewer: no strip, just the rows', () => {
    expect(html(10)).not.toContain('data-testid="pager"')
    expect((html(10).match(/data-testid="row"/g) || []).length).toBe(10)
    expect(html(0)).not.toContain('data-testid="pager"')
  })
})
