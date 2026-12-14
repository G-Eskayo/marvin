import { useCallback, useEffect, useRef, useState } from 'react'
import { buildNow, durationText, stripFor } from '../lib/next_step.js'
import { itemTarget, targetKey, prKeyTarget } from '../lib/workshop_item.js'
import WorkshopItem from './WorkshopItem.jsx'
import ParallelToggle from './ParallelToggle.jsx'
import ChatHelpers from './ChatHelpers.jsx'
import { NOW_TOPICS, SHOWN_ROWS, loadSaved, readEvents, patchSectionState, readSectionState, readSources, save, shownRows, writeSectionState, filterSections, readLastLooked, writeLastLooked, newSinceLastLooked, lastLookedSession } from '../lib/workshop_feed.js'
import { helperFor, helperNames } from '../lib/mr_groups.js'
import { FetchBanner, CorrectionNotice, AutoMergeBanner, ParitySummary, ApproveDenyActions, verdictGlyph } from './MrReview.jsx'
import ActivityBanner from './ActivityBanner.jsx'

// Workshop (ADR 0080, #862): the merge of Activity and MR Review. Only its Now view is built; Projects, Shipped and
// Proposals point at today's screens until #864. Built to the approved mock-up (marvin-instance
// docs/screenshots/review-tab-now-{1440,860}.png).

const storage = () => {
  try { return globalThis.localStorage } catch { return null }
}

// The Now feed, read on mount and on every trigger that changes it (mr:refresh, board/activity/agents/queue pings).
// No timer. App owns it so the tab's dot counts "Your move" while another tab is open.
export function useWorkshopNow() {
  const [state, setState] = useState(() => {
    const saved = loadSaved(storage())
    return saved ? { value: saved.value, events: saved.events, at: saved.at, failed: [], loaded: false, saved: true, projects: null, helperTabs: [] } : { value: null, events: new Map(), at: null, failed: [], loaded: false, saved: false, projects: null, helperTabs: [] }
  })
  const [correction, setCorrection] = useState(null)
  const latest = useRef(state)
  latest.current = state
  const running = useRef(null)

  const dismissCorrection = useCallback(() => setCorrection(null), [])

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

        // Fetch projects and helperTabs
        let projects = null
        let helperTabs = []
        try { projects = await api.mr.projects?.() } catch { projects = null }
        try {
          const result = await api.mr.helperTabs?.()
          helperTabs = Array.isArray(result) ? result : []
        } catch { helperTabs = [] }

        setState({ value: neverRead ? null : value, events: events.size || !failed.length ? events : latest.current.events, at, failed, causes, loaded: true, saved: latest.current.saved, projects, helperTabs })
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
    const offCorrected = api?.mr?.onCorrected?.((c) => setCorrection({ ...c, at: Date.now() })) || (() => {})
    return () => { offMr(); offTrigger(); offCorrected() }
  }, [load])

  const now = state.value ? buildNow({ ...state.value, events: state.events, projects: state.projects }) : null
  return { ...state, now, reload: load, correction, dismissCorrection }
}

const VIEWS = [
  ['now', 'Now'],
  ['projects', 'Projects'],
  ['shipped', 'Shipped'],
  ['proposals', 'Proposals']
]

export function WorkshopControl({ onPick }) {
  return (
    <div className="inline-flex flex-wrap gap-1 rounded-lg border border-neutral-800 p-1" role="tablist">
      {VIEWS.map(([id, label]) => (
        <button key={id} role="tab" aria-selected={id === 'now'} onClick={() => onPick(id)}
          className={`whitespace-nowrap rounded-md px-3 py-1.5 text-sm ${id === 'now' ? 'bg-neutral-800 text-white' : 'text-neutral-400 hover:text-neutral-200'}`}>
          {label}
        </button>
      ))}
    </div>
  )
}

// A section whose header opens and closes it (owner, PR #1030).
function Section({ id, title, aside, children, testid, ui }) {
  const collapsed = !!ui.state[id]?.collapsed
  return (
    <section className="mt-6" data-testid={testid} data-collapsed={collapsed ? 'yes' : 'no'}>
      <button onClick={() => ui.set(id, { collapsed: !collapsed })} aria-expanded={!collapsed}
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

// More than SHOWN_ROWS rows: the first ten, then "▸ Show all N"; once shown, "Show fewer".
function ShowAll({ id, list, ui }) {
  if (list.length <= SHOWN_ROWS) return null
  const all = !!ui.state[id]?.all
  return (
    <button onClick={() => ui.set(id, { all: !all })} data-testid="show-all"
      className="w-full px-4 py-3 text-left text-sm text-neutral-400 hover:text-neutral-200">
      {all ? '▾ Show fewer' : `▸ Show all ${list.length}`}
    </button>
  )
}

const Box = ({ tone, children }) => (
  <div className={`divide-y overflow-hidden rounded-lg border ${tone === 'stuck' ? 'divide-red-900/40 border-red-900/60 bg-red-950/40' : 'divide-neutral-800 border-neutral-800 bg-neutral-900/70'}`}>{children}</div>
)

const VERB_TONE = { stuck: 'text-red-400', yours: 'text-amber-400', marvin: 'text-sky-400', next: 'text-neutral-300', waiting: 'text-neutral-400' }
const BAR = { passed: 'bg-emerald-700', running: 'bg-sky-400', failed: 'bg-red-500', stalled: 'bg-amber-500', 'needs-rebase': 'bg-amber-500', skipped: 'bg-neutral-700', pending: 'bg-neutral-800' }

function Chip({ project }) {
  if (!project) return null
  return <span className="mr-1.5 inline-block rounded border border-neutral-700 px-1.5 text-[11px] leading-4 text-neutral-300">{project}</span>
}

// A queue line that only repeats the row's verb is left out (the owner's "Hide the line", PR #987).
const SAID_BY_VERB = /Decisions? (?:is|are) waiting for you|asks you to choose without options|your answers aren't built yet/
const queueReason = (pr) => (pr?.mergeQueue?.reason && !SAID_BY_VERB.test(pr.mergeQueue.reason) ? pr.mergeQueue.reason : null)

// "02:10" today, "Oct 8 02:10" before today.
export function clock(ms, now = Date.now()) {
  if (ms == null) return null
  const d = new Date(ms)
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
  return d.toDateString() === new Date(now).toDateString() ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`
}

// What follows the chip on the grey line, in the mock-up's order.
export function metaFor(item, section, now = Date.now()) {
  const parts = []
  const pr = item.pr
  if (section === 'waiting') {
    parts.push(`#${item.number}`)
    if (item.priority) parts.push(item.priority)
    if (item.ticket?.reason) parts.push(item.ticket.reason)
    return parts
  }
  if (section === 'next') {
    parts.push(`#${item.number}`)
    if (item.priority) parts.push(item.priority)
    if (item.step.verb === 'Rework') parts.push('sent back')
    return parts
  }
  if (section !== 'marvin' && section !== 'stuck' && item.priority) parts.push(item.priority)
  if (item.type === 'pr') {
    parts.push(`PR #${item.number}`)
    if (item.ticketNumber != null) parts.push(`closes #${item.ticketNumber}`)
  } else if (item.type === 'ticket') {
    parts.push(`#${item.number}`)
  } else {
    parts.push('proposal')
  }
  if (section === 'yours') {
    if (item.type === 'ticket') {
      parts.push('ticket', (item.step.verb === 'Give info' || /^Answer \d+ decision/.test(item.step.verb)) ? 'needs-info' : 'ready-for-human')
      if (item.unblocks?.count > 0) parts.push(`unblocks ${item.unblocks.count}`)
    }
    if (pr?.checks?.state === 'passing') parts.push('checks passed')
    if (pr?.mockups?.length) parts.push('mock-up')
    if (queueReason(pr) && item.step.verb !== 'Approve') parts.push(queueReason(pr))
  }
  if (section === 'marvin') {
    const runs = pr?.checks?.runs
    if (item.step.verb === 'Checks running' && Array.isArray(runs) && runs.length) parts.push(`GitHub checks ${runs.filter((r) => r.state && r.state !== 'pending').length} of ${runs.length}`)
    if (pr?.sentBack) parts.push(item.worker ? 'sent back, fix in progress' : 'sent back')
    else if (queueReason(pr) && item.step.verb !== 'Checks running') parts.push(queueReason(pr))
    if (item.worker) parts.push(item.worker)
    const ran = durationText(item.startedAt, now)
    if (ran) parts.push(ran)
  }
  if (section === 'stuck') {
    if (item.worker) parts.push(`held on ${item.worker}`)
    const since = clock(item.step.stuckSince, now)
    if (item.step.verb === 'No movement') parts.push(since ? `no movement since ${since}` : 'no movement')
    else if (item.step.verb === 'Build failed') parts.push(since ? `build failed ${since}` : 'build failed')
    else parts.push(item.step.verb.toLowerCase())
  }
  return parts
}

export function leftLabel(item, section, now = Date.now()) {
  if (section === 'stuck') {
    const d = durationText(item.step.stuckSince, now)
    return `Stuck${d ? ` ${d}` : ''} · ${item.step.owner === 'marvin' ? 'MARVIN' : 'nobody'}`
  }
  return item.step.verb
}

function rightLabel(item, section, now) {
  if (section === 'yours') {
    const d = durationText(item.since, now)
    return d ? `waiting ${d}` : null
  }
  if (section === 'marvin') return item.step.phase
  if (section === 'next') return 'ready'
  return null
}

function Row({ item, section, onOpen, reload, now, projects = [], helperTabs = [] }) {
  const strip = section === 'marvin' ? stripFor(item, now) : []
  const helper = item.type === 'pr' && item.pr ? helperFor(item.pr, helperNames(projects.find((p) => p.id === item.project)), helperTabs) : null
  const verdict = item.type === 'pr' && item.pr ? verdictGlyph(item.pr) : null
  const isPrRow = item.type === 'pr' && item.pr
  const Wrapper = isPrRow ? 'div' : 'button'
  const wrapperProps = isPrRow ? {
    role: 'button',
    tabIndex: 0,
    onClick: () => onOpen(item),
    onKeyDown: (e) => {
      if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
        e.preventDefault()
        onOpen(item)
      }
    }
  } : {
    onClick: () => onOpen(item)
  }

  return (
    <div>
      <Wrapper {...wrapperProps} data-testid="now-row" data-section={section} data-key={item.key}
        className={`flex w-full min-w-0 flex-col gap-2 px-4 py-3 text-left hover:bg-white/[0.03] lg:flex-row lg:items-center lg:gap-0 ${isPrRow ? 'cursor-pointer' : ''}`}>
        <span className={`shrink-0 text-sm font-semibold lg:w-[164px] ${VERB_TONE[section]}`}>{leftLabel(item, section, now)}</span>
        <span className="flex w-full min-w-0 flex-1 items-center gap-4 lg:w-auto">
          <span className="min-w-0 flex-1">
            <span className="block break-words text-sm text-neutral-100 [overflow-wrap:anywhere]">{item.title}</span>
            <span className="mt-0.5 block break-words text-xs text-neutral-500 [overflow-wrap:anywhere]">
              <Chip project={item.project} />
              {metaFor(item, section, now).join(' · ')}{verdict ? ` · ${verdict}` : ''}{helper ? ` · ${helper.label}` : ''}
            </span>
            {strip.length > 0 && (
              <span className="mt-1.5 flex gap-1" aria-label="stages">
                {strip.map((s, i) => <span key={i} className={`h-[3px] w-[22px] rounded-sm ${BAR[s] || BAR.pending}`} />)}
              </span>
            )}
            {isPrRow && section === 'yours' && (
              <div onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()} className="mt-3">
                <ApproveDenyActions pr={item.pr} onApproved={reload} onDenied={reload} />
              </div>
            )}
          </span>
          <span className="shrink-0 text-xs text-neutral-400">{rightLabel(item, section, now)}</span>
        </span>
      </Wrapper>
      {section === 'yours' && item.unblocks?.count > 0 && (
        <div className="border-t border-neutral-800 px-4 py-2 text-xs text-neutral-400">
          <p className="font-medium">Unblocks {item.unblocks.count}:</p>
          <ul className="ml-2 space-y-0.5">
            {item.unblocks.items.map((u) => (
              <li key={u.number} className="truncate">• {u.title}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function Empty({ children }) {
  return <p className="px-4 py-3 text-sm text-neutral-500">{children}</p>
}

// What a key press does to the Now view's search box (#1202): "focus" for / or ⌘F when you aren't already typing
// somewhere (so "app/" can be typed), "clear" for Escape inside the box, otherwise nothing.
export function searchKeyAction(e, { typing = false, inSearch = false } = {}) {
  if (!e) return null
  if (e.key === 'Escape') return inSearch ? 'clear' : null
  if (typing) return null
  if (e.key === '/' || (e.metaKey && (e.key === 'f' || e.key === 'F'))) return 'focus'
  return null
}

const storageOf = () => {
  try { return globalThis.localStorage } catch { return null }
}

const ACTIVITY_BANNER_IDS = ['pipeline:breaker', 'deploy:missing:']

export function WorkshopNow({ feed, onOpen, onOpenMr, onOpenTicket, now = Date.now(), store = storageOf(), defaultQuery = '' }) {
  const [sectionState, setSectionState] = useState(() => readSectionState(store))
  const [query, setQuery] = useState(defaultQuery)
  const inputRef = useRef(null)
  const matchCountRef = useRef(null)
  // The time of the previous visit, read once per mount and before this visit is recorded (review finding, PR #1593).
  const [looked] = useState(() => lastLookedSession(store))

  // Record this visit once the list is on screen (never on the Loading render), at the time it was first shown.
  const hasData = !!(feed.now || feed.value)
  useEffect(() => { if (hasData) looked.markLooked(now) }, [hasData])

  // Global / and ⌘F focus listener
  useEffect(() => {
    const handleKeyDown = (e) => {
      const t = e.target
      const typing = t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t?.isContentEditable === true
      const action = searchKeyAction(e, { typing, inSearch: !!inputRef.current && inputRef.current === document.activeElement })
      if (action === 'focus' && inputRef.current) { e.preventDefault(); inputRef.current.focus() }
      if (action === 'clear') setQuery('')
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  const ui = {
    state: sectionState,
    set: (id, patch) => setSectionState((s) => {
      const next = patchSectionState(s, id, patch)
      writeSectionState(store, next)
      return next
    })
  }

  // Mark PR items as seen only when WorkshopNow is actually rendered
  useEffect(() => {
    const api = globalThis.window?.api
    if (feed?.value?.prs && api?.mr?.markSeen) {
      const prKeys = feed.value.prs.map((pr) => pr.key).filter(Boolean)
      if (prKeys.length) api.mr.markSeen?.(prKeys).catch(() => {})
    }
  }, [feed?.value?.prs])
  const data = feed.now
  const stale = feed.failed?.length > 0
  if (!data) {
    const failedList = [...(feed.failed || []), ...(feed.causes || [])].join(', ')
    return feed.loaded
      ? <p className="mt-6 text-sm text-red-400">{`Can’t reach GitHub yet (${failedList}), and nothing is saved from an earlier read.`}</p>
      : <p className="mt-6 text-sm text-neutral-500">Loading…</p>
  }

  // Apply query filter or use original sections
  const active = query.trim() !== ''      // one flag for "searching": a whitespace-only query is no query
  const filteredSections = (active && filterSections(data.sections, query)) || data.sections
  const { stuck, yours, marvin, next, waiting } = filteredSections
  const totalMatches = Object.values(filteredSections).reduce((s, arr) => s + arr.length, 0)
  const noMatches = active && totalMatches === 0

  const asOf = feed.at ? new Date(feed.at).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : null
  const projects = Array.isArray(feed.projects) ? feed.projects : []
  const helperTabs = Array.isArray(feed.helperTabs) ? feed.helperTabs : []
  const rows = (list, section) => list.map((item) => <Row key={item.key} item={item} section={section} onOpen={onOpen} reload={feed.reload} now={now} projects={projects} helperTabs={helperTabs} />)
  const long = (list, section) => (
    <>
      {rows(shownRows(list, !!sectionState[section]?.all), section)}
      <ShowAll id={section} list={list} ui={ui} />
    </>
  )
  const nextOpen = !!sectionState.next?.all
  const waitingOpen = sectionState.waiting ? !sectionState.waiting.collapsed : false

  return (
    <div className="flex flex-col gap-4 p-6">
      <ActivityBanner ids={ACTIVITY_BANNER_IDS} />
      <AutoMergeBanner report={feed.value?.amReport} />
      <FetchBanner status={feed.value?.prStatus} />
      {feed.correction && <CorrectionNotice notice={feed.correction} onDismiss={feed.dismissCorrection} />}
      <ParitySummary parity={feed.value?.parity} />
      <div>
      {/* Search input and match count */}
      <div className="mb-4 flex items-center gap-2">
        <div className="relative flex-1">
          <input
            ref={inputRef}
            type="text"
            placeholder="Search: ticket #, title, project, label, priority..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full rounded-md border border-neutral-700 bg-neutral-900 px-3 py-2 text-sm text-neutral-100 placeholder-neutral-500 focus:border-neutral-500 focus:outline-none"
            aria-label="Search Workshop items"
          />
          {query && (
            <button
              onClick={() => setQuery('')}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-neutral-500 hover:text-neutral-300"
              aria-label="Clear search"
            >
              X
            </button>
          )}
        </div>
      </div>

      {/* Match count region */}
      <div
        ref={matchCountRef}
        className="text-xs text-neutral-500 mb-2"
        aria-live="polite"
        aria-atomic="true"
      >
        {active && !noMatches && `Showing ${totalMatches} match${totalMatches === 1 ? '' : 'es'}`}
        {active && noMatches && <span className="text-neutral-400">No items match your search.</span>}
      </div>

      {/* Zero matches message */}
      {noMatches && (
        <div className="mt-6 text-center">
          <p className="text-sm text-neutral-400">No items match "{query}".</p>
          <p className="mt-2 text-xs text-neutral-500">Try a different search term.</p>
        </div>
      )}

      {/* Normal view when no query or when there are matches */}
      {!noMatches && (
        <>
          {stale && (
            <p className="mt-4 rounded-md border border-amber-900/60 bg-amber-950/30 px-3 py-2 text-xs text-amber-300" data-testid="as-of">
              Can’t read {feed.failed.join(', ')} right now{feed.causes?.length ? ` (${feed.causes.join('; ')})` : ''}: showing the last known list{asOf ? `, as of ${asOf}` : ''}.
            </p>
          )}
          <ParallelToggle />
          <ChatHelpers onOpenTicket={onOpenTicket} onOpenMr={onOpenMr} />

          {/* New since last looked group */}
          {!active && (() => {
            const lastLooked = looked.seen
            if (!lastLooked) return null
            const allSections = { stuck: data.sections.stuck, yours: data.sections.yours, marvin: data.sections.marvin, next: data.sections.next, waiting: data.sections.waiting }
            const allItems = []
            for (const [sectionId, items] of Object.entries(allSections)) {
              for (const item of items) {
                allItems.push({ ...item, section: sectionId })
              }
            }
            const newer = newSinceLastLooked(allItems, lastLooked)
            return newer.length > 0 ? (
              <section className="mt-6" data-testid="now-new">
                <h2 className="mb-2 text-xs font-semibold uppercase tracking-[0.12em] text-neutral-400">
                  <span className="mr-1.5 inline-block w-2">●</span>New since you last looked
                </h2>
                <Box>
                  {newer.map((item) => <Row key={item.key} item={item} section={item.section} onOpen={onOpen} reload={feed.reload} now={now} />)}
                </Box>
              </section>
            ) : null
          })()}

          {stuck.length > 0 && (
            <Section id="stuck" ui={ui} title={active ? 'Stuck (filtered)' : 'Stuck'} aside="nobody’s move, or over its limit (I5)" testid="now-stuck">
              <Box tone="stuck">{active ? rows(stuck, 'stuck') : long(stuck, 'stuck')}</Box>
            </Section>
          )}
          {yours.length > 0 && (
            <Section id="yours" ui={ui} title={active ? 'Your move (filtered)' : 'Your move'} aside={`priority, then oldest wait · ${yours.length}`} testid="now-yours">
              <Box>{active ? rows(yours, 'yours') : long(yours, 'yours')}</Box>
            </Section>
          )}
          {!active && yours.length === 0 && (
            <Section id="yours" ui={ui} title="Your move" aside={`priority, then oldest wait · 0`} testid="now-yours">
              <Box><Empty>{stale ? 'Nothing waiting on you in the last known list.' : 'Nothing waiting on you.'}</Empty></Box>
            </Section>
          )}
          {marvin.length > 0 && (
            <Section id="marvin" ui={ui} title={active ? 'MARVIN is on it (filtered)' : 'MARVIN is on it'} aside={`all ${marvin.length} · everything in motion`} testid="now-marvin">
              <Box>{active ? rows(marvin, 'marvin') : long(marvin, 'marvin')}</Box>
            </Section>
          )}
          {!active && marvin.length === 0 && (
            <Section id="marvin" ui={ui} title="MARVIN is on it" aside={`all 0 · everything in motion`} testid="now-marvin">
              <Box><Empty>Nothing in motion.</Empty></Box>
            </Section>
          )}
          {next.length > 0 && (
            <Section id="next" ui={ui} title={active ? 'Up next (filtered)' : 'Up next'} aside="the pipeline’s queue" testid="now-next">
              <Box>
                {rows(active || nextOpen ? next : next.slice(0, 1), 'next')}
                {!active && next.length > 1 && (
                  <button onClick={() => ui.set('next', { all: !nextOpen })} className="w-full px-4 py-3 text-left text-sm text-neutral-400 hover:text-neutral-200">
                    {nextOpen ? '▾ Show fewer' : `▸ ${next.length - 1} more ready`}
                  </button>
                )}
              </Box>
            </Section>
          )}
          {!active && next.length === 0 && (
            <Section id="next" ui={ui} title="Up next" aside="the pipeline’s queue" testid="now-next">
              <Box><Empty>Nothing ready.</Empty></Box>
            </Section>
          )}
          {waiting.length > 0 && (
            // Held, blocked and untriaged: nobody's move yet, so one closed line (owner, PR #1030).
            <section className="mt-4" data-testid="now-waiting" data-collapsed={active ? 'no' : (waitingOpen ? 'no' : 'yes')}>
              <Box>
                <button onClick={() => !active && ui.set('waiting', { collapsed: waitingOpen })} aria-expanded={active ? true : waitingOpen}
                  className="w-full px-4 py-3 text-left text-sm text-neutral-400 hover:text-neutral-200">
                  {active || waitingOpen ? '▾' : '▸'} {waiting.length} waiting on something else
                </button>
                {(active || waitingOpen) && rows(waiting, 'waiting')}
              </Box>
            </section>
          )}
          <p className="mt-3 text-xs text-neutral-500">Device columns and machine health: Health tab.</p>
        </>
      )}
      </div>
    </div>
  )
}

// The page a navigation asks for, picked while rendering (not in an effect), so a deep link from Docs, Related or
// another tab draws the item on its first frame, never a flash of Now first. Each navigation is acted on once (`at`).
export function useOpenItem(nav) {
  const [state, setState] = useState(() => ({ at: nav?.at ?? null, target: nav?.tab === 'workshop' ? itemTarget(nav) : null }))
  let current = state
  if ((nav?.at ?? null) !== state.at && nav?.tab === 'workshop') {
    current = { at: nav.at, target: itemTarget(nav) }
    setState(current)
  }
  const open = useCallback((t) => setState((s) => ({ ...s, target: t ? itemTarget({ item: t }) : null })), [])
  return [current.target, open]
}

// Where the item page's Docs→ and Board→ go (#1504): Board→ opens the project's board, Docs→ the Docs tab.
export function itemNavHandlers(navigate) {
  return {
    onOpenDocs: (projectId, path) => navigate('docs', { projectId, path }),
    onOpenBoard: (repo) => navigate('activity', { repo })
  }
}

export default function WorkshopTab({ feed, navigate, nav = null }) {
  const [target, setTarget] = useOpenItem(nav)
  const pick = (id) => {
    if (id === 'projects') navigate('activity')
    else if (id === 'shipped') navigate('mr-review', { view: 'merged' })
    else if (id === 'proposals') navigate('mr-review', { view: 'proposals' })
  }
  // A ticket or PR row opens the item page (#863); a proposal still opens MR Review's Proposals until #864.
  const open = (item) => {
    if (item.type === 'pr') setTarget({ repo: item.repo, pr: item.number })
    else if (item.type === 'ticket') setTarget({ repo: item.repo, ticket: item.number })
    else navigate('mr-review', { view: 'proposals' })
  }
  const onOpenMr = (prKey) => {
    const target = prKeyTarget(prKey)
    if (target) setTarget(target)
  }
  const onOpenTicket = (repo, number) => {
    setTarget({ repo, ticket: number })
  }
  if (target) {
    return (
      <WorkshopItem key={targetKey(target)} target={target} feed={feed} onBack={() => setTarget(null)} onOpenItem={setTarget}
        {...itemNavHandlers(navigate)} />
    )
  }
  return (
    <div className="max-w-[1100px] px-4 py-5 lg:px-6" data-testid="workshop">
      <WorkshopControl onPick={pick} />
      <WorkshopNow feed={feed} onOpen={open} onOpenMr={onOpenMr} onOpenTicket={onOpenTicket} />
    </div>
  )
}
