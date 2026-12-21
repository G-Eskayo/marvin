// Pages for long Workshop lists (#1766, owner 2026-12-14): 10 rows a page, moved with <<< segments n/N >>>.
// Pure, so the paging rules are tested without React. Time O(n) for the anchor lookup, space O(page).

export const PAGE_SIZE = 10
export const MAX_SEGMENTS = 12 // past this many pages the segment row collapses with …

const toInt = (v) => (typeof v === 'number' && Number.isFinite(v) ? Math.trunc(v) : 0)

// The rows one page shows. `anchor` is the key of the first row the viewer last looked at: while it's still in the
// list, the page follows it, so items arriving above don't push the viewer onto another page. A vanished anchor
// (merged, closed) falls back to the saved page, clamped, so a shrinking list never lands on an empty page.
export function pageView(list, { page, anchor } = {}, size = PAGE_SIZE) {
  const all = Array.isArray(list) ? list : []
  const total = all.length
  const pages = Math.max(1, Math.ceil(total / size))
  let p = toInt(page)
  if (anchor != null) {
    const at = all.findIndex((item) => item?.key === anchor)
    if (at >= 0) p = Math.floor(at / size)
  }
  p = Math.min(pages - 1, Math.max(0, p))
  const rows = all.slice(p * size, p * size + size)
  return { rows, page: p, pages, total, start: total ? p * size + 1 : 0, end: p * size + rows.length }
}

// One segment per page; past MAX_SEGMENTS: the first, the last and the 5 around the current page, '…' in the gaps.
export function pageSegments(page, pages, max = MAX_SEGMENTS) {
  if (pages <= max) return Array.from({ length: pages }, (_, i) => i)
  const keep = new Set([0, pages - 1])
  for (let i = page - 2; i <= page + 2; i++) if (i >= 0 && i < pages) keep.add(i)
  const out = []
  let prev = -1
  for (const i of [...keep].sort((a, b) => a - b)) {
    if (i - prev > 1) out.push('…')
    out.push(i)
    prev = i
  }
  return out
}

// What a key press does to the focused list. Never while typing (a filter box) or with a modifier held, so ⌘← and
// ⌥← keep their usual meanings.
export function pagerKeyAction(e, { typing = false } = {}) {
  if (typing || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return null
  return { ArrowLeft: 'prev', ArrowRight: 'next', Home: 'first', End: 'last' }[e.key] ?? null
}
