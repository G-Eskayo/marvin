import { Row } from '../Row.jsx'
import { Section, Box, Empty } from '../Section.jsx'

export function NextSection({ data, ui, onOpen, reload, now }) {
  const nextOpen = !!ui.state.next?.all
  return (
    <Section id="next" ui={ui} title="Up next" aside="the pipeline's queue" testid="now-next">
      <Box>
        {data.next.length === 0 && <Empty>Nothing ready.</Empty>}
        {data.next.slice(0, nextOpen ? undefined : 1).map((item) => (
          <Row key={item.key} item={item} section="next" onOpen={onOpen} reload={reload} now={now} />
        ))}
        {data.next.length > 1 && (
          <button onClick={() => ui.set('next', { all: !nextOpen })} className="w-full px-4 py-3 text-left text-sm text-neutral-400 hover:text-neutral-200">
            {nextOpen ? '▾ Show fewer' : `▸ ${data.next.length - 1} more ready`}
          </button>
        )}
      </Box>
    </Section>
  )
}
