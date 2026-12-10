import { SHOWN_ROWS, shownRows } from '../../lib/workshop_feed.js'
import { Row } from './Row.jsx'

export function Section({ id, title, aside, children, testid, ui }) {
  const collapsed = !!ui?.state?.[id]?.collapsed
  return (
    <section className="mt-6" data-testid={testid} data-collapsed={collapsed ? 'yes' : 'no'}>
      <button onClick={() => ui?.set?.(id, { collapsed: !collapsed })} aria-expanded={!collapsed}
        className="mb-2 flex w-full flex-wrap items-baseline justify-between gap-x-4 gap-y-1 text-left">
        <h2 className="text-xs font-semibold uppercase tracking-[0.12em] text-neutral-400">
          <span className="mr-1.5 inline-block w-2 text-neutral-500">{collapsed ? '▸' : '▾'}</span>{title}
        </h2>
        <span className="text-xs font-medium text-neutral-500">{aside}</span>
      </button>
      {!collapsed && children}
    </section>
  )
}

export function ShowAll({ id, list, ui }) {
  if (!list || !Array.isArray(list) || list.length <= SHOWN_ROWS) return null
  const all = !!ui?.state?.[id]?.all
  return (
    <button onClick={() => ui?.set?.(id, { all: !all })} data-testid="show-all"
      className="w-full px-4 py-3 text-left text-sm text-neutral-400 hover:text-neutral-200">
      {all ? '▾ Show fewer' : `▸ Show all ${list.length}`}
    </button>
  )
}

export const Box = ({ tone, children }) => (
  <div className={`divide-y overflow-hidden rounded-lg border ${tone === 'stuck' ? 'divide-red-900/40 border-red-900/60 bg-red-950/40' : 'divide-neutral-800 border-neutral-800 bg-neutral-900/70'}`}>{children}</div>
)

export const Empty = ({ children }) => (
  <p className="px-4 py-3 text-sm text-neutral-500">{children}</p>
)

export function RowList({ list, section, onOpen, reload, now, ui }) {
  if (!list || !Array.isArray(list)) return null
  const rows = (l) => l.map((item) => <Row key={item.key} item={item} section={section} onOpen={onOpen} reload={reload} now={now} />)
  const shown = shownRows(list, !!ui?.state?.[section]?.all)
  return (
    <>
      {rows(shown)}
      <ShowAll id={section} list={list} ui={ui} />
    </>
  )
}
