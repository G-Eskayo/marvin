import { createContext, useContext, useCallback, useEffect, useRef, useState } from 'react'
import { buildNow } from '../../lib/next_step.js'
import { itemTarget, targetKey } from '../../lib/workshop_item.js'
import { NOW_TOPICS, loadSaved, readEvents, readSources, save } from '../../lib/workshop_feed.js'

const WorkshopContext = createContext(null)

const storage = () => {
  try { return globalThis.localStorage } catch { return null }
}

export function useWorkshopFeed() {
  const context = useContext(WorkshopContext)
  if (!context) throw new Error('useWorkshopFeed must be used inside WorkshopProvider')
  return context
}

export function WorkshopProvider({ children, initialFeed = null }) {
  const [state, setState] = useState(() => {
    if (initialFeed) {
      return { ...initialFeed, reload: null }
    }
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
        // marvin#1466: GitHub unreachable with nothing read or saved before: no list at all ("can't reach GitHub yet"),
        // never an empty one that reads as "nothing waiting".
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
    if (!initialFeed) {
      load()
      const api = globalThis.window?.api
      const offMr = api?.mr?.onRefresh?.(load) || (() => {})
      const offTrigger = api?.triggers?.on?.((t) => NOW_TOPICS.has(t?.topic) && load()) || (() => {})
      return () => { offMr(); offTrigger() }
    }
  }, [load, initialFeed])

  const now = state.value ? buildNow({ ...state.value, events: state.events }) : null
  return (
    <WorkshopContext.Provider value={{ ...state, now, reload: load }}>
      {children}
    </WorkshopContext.Provider>
  )
}
