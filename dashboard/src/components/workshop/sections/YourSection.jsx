import { Section, Box, Empty, RowList } from '../Section.jsx'

export function YourSection({ data, ui, onOpen, reload, now, stale }) {
  return (
    <Section id="yours" ui={ui} title="Your move" aside={`priority, then oldest wait · ${data.yours.length}`} testid="now-yours">
      <Box>
        {data.yours.length ? (
          <RowList list={data.yours} section="yours" onOpen={onOpen} reload={reload} now={now} ui={ui} />
        ) : (
          <Empty>{stale ? 'Nothing waiting on you in the last known list.' : 'Nothing waiting on you.'}</Empty>
        )}
      </Box>
    </Section>
  )
}
