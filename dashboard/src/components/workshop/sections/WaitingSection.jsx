import { Box, RowList } from '../Section.jsx'

export function WaitingSection({ data, ui, onOpen, reload, now }) {
  if (!data.waiting.length) return null
  const waitingOpen = ui.state.waiting ? !ui.state.waiting.collapsed : false
  return (
    <section className="mt-4" data-testid="now-waiting" data-collapsed={waitingOpen ? 'no' : 'yes'}>
      <Box>
        <button onClick={() => ui.set('waiting', { collapsed: waitingOpen })} aria-expanded={waitingOpen}
          className="w-full px-4 py-3 text-left text-sm text-neutral-400 hover:text-neutral-200">
          {waitingOpen ? '▾' : '▸'} {data.waiting.length} waiting on something else
        </button>
        {waitingOpen && <RowList list={data.waiting} section="waiting" onOpen={onOpen} reload={reload} now={now} ui={ui} />}
      </Box>
    </section>
  )
}
