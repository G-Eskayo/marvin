import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { MarvinSizeView, MarvinSizeBody, formatBytes, axisTick, summarize, TREND_PARTS } from '../src/components/MarvinSizePanel.jsx'

const text = (h) => h.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')
// The element tree, walked without a DOM (the repo's pattern: addon_not_set_up.test.jsx).
function all(node, test, out = []) {
  if (!node || typeof node !== 'object') return out
  if (Array.isArray(node)) { node.forEach((n) => all(n, test, out)); return out }
  if (test(node)) out.push(node)
  all(node.props?.children, test, out)
  return out
}
const totals = { venv: 512 * 1024, node_modules: 3 * 1024 * 1024, logs: 'not measured (protected)', models_borrowed: 50 * 1024 * 1024 }
const folders = { node_modules: { '.agents/dashboard/node_modules': 2 * 1024 * 1024, '.agents/site/node_modules': 1024 * 1024 } }

describe('MarvinSizePanel', () => {
  it('the total counts measured parts only: no borrowed models, and says when a part was not measured', () => {
    const t = text(renderToStaticMarkup(<MarvinSizeView totals={totals} trend={[]} folders={{}} />))
    expect(t).toContain('at least 3.5 GB') // 3 GB + 512 MB; the 50 GB of borrowed models is not MARVIN's
    expect(t).toContain('1 part not measured')
    expect(t).toContain('logs not measured (protected)')
    expect(t).not.toContain('models_borrowed')
  })

  it('rows run largest first with an unmeasured part last', () => {
    expect(summarize(totals).rows.map(([p]) => p)).toEqual(['node_modules', 'venv', 'logs'])
    expect(summarize({ a: 1, b: 2 })).toEqual({ rows: [['b', 2], ['a', 1]], totalKb: 3, unmeasured: 0 })
  })

  it('clicking a part selects it, clicking it again clears it', () => {
    const onSelectPart = vi.fn()
    const rows = (sel) => all(MarvinSizeBody({ totals, folders, selectedPart: sel, onSelectPart }), (n) => n.props?.['data-part'])
    rows(null).find((r) => r.props['data-part'] === 'node_modules').props.onClick()
    expect(onSelectPart).toHaveBeenLastCalledWith('node_modules')
    rows('node_modules').find((r) => r.props['data-part'] === 'node_modules').props.onClick()
    expect(onSelectPart).toHaveBeenLastCalledWith(null)
  })

  it('a selected part shows its folders with sizes; nothing shows before a part is chosen', () => {
    const before = text(renderToStaticMarkup(<MarvinSizeBody totals={totals} folders={folders} />))
    expect(before).not.toContain('node_modules folders')
    const after = renderToStaticMarkup(<MarvinSizeBody totals={totals} folders={folders} selectedPart="node_modules" />)
    expect(after).toContain('data-folders="node_modules"')
    expect(text(after)).toContain('.agents/dashboard/node_modules 2.0 GB')
    expect(text(after)).toContain('.agents/site/node_modules 1.0 GB')
  })

  it('a part with no folder data selected shows no empty drill-down', () => {
    const h = renderToStaticMarkup(<MarvinSizeBody totals={totals} folders={folders} selectedPart="venv" />)
    expect(h).not.toContain('data-folders')
  })

  it('long folder paths wrap and sizes never shrink, so a narrow window does not push them out', () => {
    const h = renderToStaticMarkup(<MarvinSizeBody totals={totals} folders={folders} selectedPart="node_modules" />)
    expect(h).toMatch(/<span class="min-w-0 break-all">\.agents\/dashboard\/node_modules<\/span><span class="shrink-0 font-mono">/)
  })

  it('the axis reads in the unit that fits, so MB-sized parts are not all "0GB"', () => {
    expect([0, 300, 5 * 1024, 1536, 2.5 * 1024 * 1024].map(axisTick)).toEqual(['0', '300 KB', '5 MB', '1.5 MB', '2.5 GB'])
  })

  it('the trend draws MARVIN parts only, never borrowed models', () => {
    expect(TREND_PARTS).not.toContain('models_borrowed')
    expect(TREND_PARTS).toEqual(expect.arrayContaining(['venv', 'node_modules', 'transcripts', 'worktrees_pipeline']))
  })

  it('a size that is not a number reads as its reason', () => {
    expect(formatBytes('not measured (timed out)')).toBe('not measured (timed out)')
    expect(formatBytes(undefined)).toBe('not measured')
    expect([512, 2048, 3 * 1024 * 1024].map(formatBytes)).toEqual(['512 KB', '2.0 MB', '3.0 GB'])
  })

  it('no data at all says so', () => {
    expect(renderToStaticMarkup(<MarvinSizeBody totals={null} />)).toContain('No MARVIN size data')
  })
})
