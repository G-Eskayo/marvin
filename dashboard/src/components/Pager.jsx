import { pageView, pageSegments, pagerKeyAction } from '../lib/pager.js'

// A long list, 10 rows a page, with the pager strip on top (#1766, owner 2026-12-14: style C, on top).
// MARVIN's mission-control look: amber monospace on near-black, a hairline rule, slanted page segments.
// `state` is { page, anchor } from the saved section state; `onChange` saves the new one. `children` draws the rows.
const MONO = { fontFamily: '"Share Tech Mono", "MARVIN Term", ui-monospace, Menlo, monospace' }

export default function Pager({ id, list, state = {}, onChange = () => {}, label = 'list', children }) {
  const view = pageView(list, state)
  const go = (p) => {
    const next = pageView(list, { page: p })
    if (next.page !== view.page) onChange({ page: next.page, anchor: next.rows[0]?.key ?? null })
  }
  if (view.pages <= 1) return children(view.rows)

  const onKeyDown = (e) => {
    const t = e.target
    const typing = t?.tagName === 'INPUT' || t?.tagName === 'TEXTAREA' || t?.isContentEditable === true
    const action = pagerKeyAction(e, { typing })
    if (!action) return
    e.preventDefault()
    go({ prev: view.page - 1, next: view.page + 1, first: 0, last: view.pages - 1 }[action])
  }
  const first = view.page === 0
  const last = view.page === view.pages - 1
  const arrow = 'px-1 text-base tracking-tighter text-[#f0b32a] enabled:hover:text-[#ff6a1f] enabled:hover:[text-shadow:0_0_8px_#ff6a1f88] disabled:cursor-default disabled:opacity-30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400'

  return (
    <div onKeyDown={onKeyDown} tabIndex={-1} aria-label={`${label}, page ${view.page + 1} of ${view.pages}`} className="outline-none">
      <div data-testid="pager" data-pager={id}
        className="flex flex-wrap items-center justify-between gap-3 border-b border-[#7a5a14] bg-[#05040Aee] px-4 py-2.5" style={MONO}>
        <span className="text-xs text-[#b08a3a]">{`${view.start}–${view.end} of ${view.total}`}</span>
        <div className="flex items-center gap-3">
          <button type="button" className={arrow} aria-label="Previous page" disabled={first} onClick={() => go(view.page - 1)}>{'<<<'}</button>
          <span className="flex items-center gap-1">
            {pageSegments(view.page, view.pages).map((s, i) => s === '…'
              ? <span key={`gap${i}`} className="px-0.5 text-xs text-[#7a5a14]" aria-hidden="true">…</span>
              : <button key={s} type="button" onClick={() => go(s)}
                  aria-label={s === view.page ? `Page ${s + 1}, current` : `Page ${s + 1}`}
                  aria-current={s === view.page ? 'page' : undefined}
                  className={`h-2.5 w-5 -skew-x-[20deg] border ${s === view.page
                    ? 'border-[#f0b32a] bg-[#f0b32a] shadow-[0_0_6px_#f0b32a88]'
                    : 'border-[#7a5a14] hover:border-[#f0b32a]'} focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400`} />)}
          </span>
          <span className="min-w-[3.5rem] text-center text-[15px] tracking-[0.08em] text-[#f0b32a]" aria-live="polite">{`${view.page + 1}/${view.pages}`}</span>
          <button type="button" className={arrow} aria-label="Next page" disabled={last} onClick={() => go(view.page + 1)}>{'>>>'}</button>
        </div>
      </div>
      {children(view.rows)}
    </div>
  )
}
