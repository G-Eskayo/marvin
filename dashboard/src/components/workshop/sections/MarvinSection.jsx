import { Section, Box, Empty, RowList } from '../Section.jsx'

export function MarvinSection({ data, ui, onOpen, reload, now }) {
  return (
    <Section id="marvin" ui={ui} title="MARVIN is on it" aside={`all ${data.marvin.length} · everything in motion`} testid="now-marvin">
      <Box>
        {data.marvin.length ? (
          <RowList list={data.marvin} section="marvin" onOpen={onOpen} reload={reload} now={now} ui={ui} />
        ) : (
          <Empty>Nothing in motion.</Empty>
        )}
      </Box>
    </Section>
  )
}
