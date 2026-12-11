import { useState } from 'react'
import { readSectionState, writeSectionState, patchSectionState } from '../../lib/workshop_feed.js'
import { StuckSection } from './sections/StuckSection.jsx'
import { YourSection } from './sections/YourSection.jsx'
import { MarvinSection } from './sections/MarvinSection.jsx'
import { NextSection } from './sections/NextSection.jsx'
import { WaitingSection } from './sections/WaitingSection.jsx'

const storageOf = () => {
  try { return globalThis.localStorage } catch { return null }
}

export function WorkshopNow({ feed, onOpen, now = Date.now(), store = storageOf() }) {
  const [sectionState, setSectionState] = useState(() => readSectionState(store))
  const ui = {
    state: sectionState,
    set: (id, patch) => setSectionState((s) => {
      const next = patchSectionState(s, id, patch)
      writeSectionState(store, next)
      return next
    })
  }
  const data = feed.now
  const stale = feed.failed?.length > 0
  if (!data) {
    return feed.loaded
      ? <p className="mt-6 text-sm text-red-400">Can't reach GitHub yet ({[...(feed.failed || []), ...(feed.causes || [])].join(', ')}), and nothing is saved from an earlier read.</p>
      : <p className="mt-6 text-sm text-neutral-500">Loading…</p>
  }
  const asOf = feed.at ? new Date(feed.at).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : null
  return (
    <div>
      {stale && (
        <p className="mt-4 rounded-md border border-amber-900/60 bg-amber-950/30 px-3 py-2 text-xs text-amber-300" data-testid="as-of">
          Can't read {feed.failed.join(', ')} right now{feed.causes?.length ? ` (${feed.causes.join('; ')})` : ''}: showing the last known list{asOf ? `, as of ${asOf}` : ''}.
        </p>
      )}
      <StuckSection data={data.sections} ui={ui} onOpen={onOpen} reload={feed.reload} now={now} />
      <YourSection data={data.sections} ui={ui} onOpen={onOpen} reload={feed.reload} now={now} stale={stale} />
      <MarvinSection data={data.sections} ui={ui} onOpen={onOpen} reload={feed.reload} now={now} />
      <NextSection data={data.sections} ui={ui} onOpen={onOpen} reload={feed.reload} now={now} />
      <WaitingSection data={data.sections} ui={ui} onOpen={onOpen} reload={feed.reload} now={now} />
      <p className="mt-3 text-xs text-neutral-500">Machines, helpers' health and the parallel toggle: Health.</p>
    </div>
  )
}
