import { useCallback, useEffect, useRef, useState } from 'react'
import { buildNow } from '../lib/next_step.js'
import { NOW_TOPICS, loadSaved, readEvents, readSources, save } from '../lib/workshop_feed.js'
import WorkshopItem from './WorkshopItem.jsx'
import { WorkshopNow } from './workshop/WorkshopNow.jsx'
import { useOpenItem, openHandler, pickHandler } from './workshop/item_link.js'
import { targetKey } from '../lib/workshop_item.js'

// Workshop (ADR 0080, #862): the merge of Activity and MR Review. Only its Now view is built; Projects, Shipped and
// Proposals point at today's screens until #864. Built to the approved mock-up (marvin-instance
// docs/screenshots/review-tab-now-{1440,860}.png).

const storage = () => {
  try { return globalThis.localStorage } catch { return null }
}

export function useWorkshopNow() {
  const [state, setState] = useState(() => {
    const saved = loadSaved(storage())
    return saved ? { value: saved.value, events: saved.events, at: saved.at, failed: [], loaded: false, saved: true } : { value: null, events: new Map(), at: null, failed: [], loaded: false, saved: false }
  })
  const latest = useRef(state)
  latest.current = state
  const running = useRef(null)

  const load = useCallback(() => {
    if (running.current) return running.current
    const api = globalThis.window?.api
    if (!api?.mr || !api?.activity?.openTickets || !api?.queue) return Promise.resolve()
    running.current = (async () => {
      try {
        const { value, failed, causes = [] } = await readSources(api, latest.current.value || undefined)
        const events = await readEvents(api, value)
        const now = Date.now()
        const at = failed.length ? latest.current.at : now
        if (!failed.length) save(storage(), value, events, now)
        const neverRead = !latest.current.value && failed.some((f) => f === 'pull requests' || f === 'tickets')
        setState({ value: neverRead ? null : value, events: events.size || !failed.length ? events : latest.current.events, at, failed, causes, loaded: true, saved: latest.current.saved })
      } catch {
        setState((s) => ({ ...s, failed: ['everything'], loaded: true }))
      } finally {
        running.current = null
      }
    })()
    return running.current
  }, [])

  useEffect(() => {
    load()
    const api = globalThis.window?.api
    const offMr = api?.mr?.onRefresh?.(load) || (() => {})
    const offTrigger = api?.triggers?.on?.((t) => NOW_TOPICS.has(t?.topic) && load()) || (() => {})
    return () => { offMr(); offTrigger() }
  }, [load])

  const now = state.value ? buildNow({ ...state.value, events: state.events }) : null
  return { ...state, now, reload: load }
}

const VIEWS = [
  ["now", "Now"],
  ["projects", "Projects"],
  ["shipped", "Shipped"],
  ["proposals", "Proposals"]
]

export function WorkshopControl({ onPick }) {
  return (
    <div className="inline-flex flex-wrap gap-1 rounded-lg border border-neutral-800 p-1" role="tablist">
      {VIEWS.map(([id, label]) => (
        <button key={id} role="tab" aria-selected={id === "now"} onClick={() => onPick(id)}
          className={`whitespace-nowrap rounded-md px-3 py-1.5 text-sm ${id === "now" ? "bg-neutral-800 text-white" : "text-neutral-400 hover:text-neutral-200"}`}>
          {label}
        </button>
      ))}
    </div>
  )
}

// Re-export from new locations for backward compatibility
export { clock, metaFor, leftLabel } from './workshop/Row.jsx'
export { WorkshopNow } from './workshop/WorkshopNow.jsx'
export { useOpenItem } from './workshop/item_link.js'

function WorkshopTabContent({ feed, navigate, nav = null }) {
  const [target, setTarget] = useOpenItem(nav)
  const pick = (id) => pickHandler(id, navigate)
  const open = (item) => openHandler(item, setTarget, navigate)
  if (target) {
    return (
      <WorkshopItem key={targetKey(target)} target={target} feed={feed} onBack={() => setTarget(null)} onOpenItem={setTarget}
        onOpenDocs={(projectId, path) => navigate("docs", { projectId, path })} />
    )
  }
  return (
    <div className="max-w-[1100px] px-4 py-5 lg:px-6" data-testid="workshop">
      <WorkshopControl onPick={pick} />
      <WorkshopNow feed={feed} onOpen={open} />
    </div>
  )
}

export default function WorkshopTab({ feed, navigate, nav = null }) {
  const feedData = useWorkshopNow()
  const feedToUse = feed || feedData
  return <WorkshopTabContent feed={feedToUse} navigate={navigate} nav={nav} />
}
