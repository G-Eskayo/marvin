import { Section, Box, RowList } from '../Section.jsx'

export function StuckSection({ data, ui, onOpen, reload, now }) {
  if (!data.stuck.length) return null
  return (
    <Section id="stuck" ui={ui} title="Stuck" aside="nobody's move, or over its limit (I5)" testid="now-stuck">
      <Box tone="stuck">
        <RowList list={data.stuck} section="stuck" onOpen={onOpen} reload={reload} now={now} ui={ui} />
      </Box>
    </Section>
  )
}
