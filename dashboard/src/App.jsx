import { useEffect, useState } from 'react'
import MetricsPage from '@components/MetricsPage.jsx'
import MrReview from '@components/MrReview.jsx'
import HealthDashboard from '@components/HealthDashboard.jsx'
import BootSequence from '@components/BootSequence.jsx'
import DocsExplorer from '@components/DocsExplorer.jsx'
import { warmDocs } from '@components/docs_warm.jsx'
import ActivityBoard from '@components/ActivityBoard.jsx'
import PortfolioHubGate from '@components/PortfolioHubGate.jsx'
import DispatchStatusBadge from '@components/DispatchStatusBadge.jsx'
import MarvinButton from '@components/MarvinButton.jsx'
import ActivityHover from '@components/ActivityHover.jsx'
import SupportTab from '@components/SupportTab.jsx'
import ItButton from '@components/ItButton.jsx'
import WorkshopTab, { useWorkshopNow } from '@components/WorkshopTab.jsx'
import { visibleTabs } from './lib/tabs.js'
import { ScrollArea, useScrollArea } from '@components/ScrollPlaces.jsx'
import { reviewDotStatus } from './lib/pr_fetch_status.js'
import { verdictAge, shownOverall } from './lib/vitals_verdict.js'
import { prKeyTarget } from './lib/workshop_item.js'


const DOT_COLOR = {
  red: 'bg-red-500',
  blue: 'bg-blue-500',
  green: 'bg-emerald-500',
  grey: 'bg-neutral-500'
}

const STATUS_LABEL = {
  red: 'New PR(s) awaiting your first look',
  blue: 'Open PR(s), already seen, still awaiting approval',
  green: 'Nothing awaiting review'
}

// Refreshed on window.api.mr.onRefresh -- pushed the moment mr_raiser.py
// raises a PR (see webhook-server/refresh_relay.js + electron/main/
// refresh_server.js) -- so this is a safety net for whatever that push
// misses (Electron wasn't running yet when the ping arrived, the ping
// came from the other machine, etc.), not the primary update path.
const FALLBACK_POLL_MS = 120000

const HEALTH_DOT_COLOR = {
  red: 'bg-red-500',
  yellow: 'bg-amber-500',
  green: 'bg-emerald-500'
}

export default function App() {
  const [activeTab, setActiveTab] = useState('metrics')
  // Cross-tab links by project: { tab, ...target, at } -- the target tab reads what it needs
  // (prKey for workshop, projectId for Docs, repo for Activity) and acts once per `at`.
  const [nav, setNav] = useState(null)
  const navigate = (tab, target = {}) => {
    setNav({ ...target, tab, at: Date.now() })
    setActiveTab(tab)
  }
  // The Workshop's item page (#863): every cross-tab link to a ticket or a PR opens its one page.
  const openItem = (repo, number, kind) => navigate('workshop', { item: { repo, [kind]: Number(number) } })
  const openPrKey = (prKey) => {
    const target = prKeyTarget(prKey)
    if (target) openItem(target.repo, target.pr, 'pr')
  }
  const [reviewStatus, setReviewStatus] = useState(null)
  const [healthStatus, setHealthStatus] = useState({ overall: null, copy: null })
  const [support, setSupport] = useState({ role: null, badge: 0 })
  // Workshop ▸ Now (#862): read on triggers, here so the tab's count shows from any tab.
  const workshop = useWorkshopNow()
  const yourMove = workshop.now?.count ?? 0
  const neverRead = !workshop.now && (workshop.failed?.length ?? 0) > 0
  // Each tab, and each list or item inside it, opens where it was last left, or at its top (#755).
  const main = useScrollArea('main', activeTab)

  // Support link (ADR 0073): the role decides the tab or the IT button; the count comes from the saved cache and
  // refreshes when support.py rewrites it.
  useEffect(() => {
    const load = () => window.api.support?.state().then((s) => setSupport({ role: s.role, badge: s.badge })).catch(() => {})
    load()
    const offFocus = window.api.support?.onFocus?.((target) => navigate('support', target)) || (() => {})
    // `marvin show` windows' "Open in Docs" (#715): this window comes forward on the Docs tab at that item.
    const offShow = window.api.show?.onOpenInDocs?.((target) => navigate('docs', target)) || (() => {})
    const offShowWorkshop = window.api.show?.onOpenInWorkshop?.((target) => navigate('workshop', { item: target })) || (() => {})
    const offTrigger = window.api.triggers.on((t) => t.topic === 'support' && load())
    return () => { offFocus(); offShow(); offShowWorkshop(); offTrigger() }
  }, [])

  // Docs speed budget (#570): pdf.js and the markdown renderer are warmed once, when the app is idle after boot.
  useEffect(() => warmDocs(), [])
  useEffect(() => {
    let cancelled = false
    async function refresh() {
      try {
        const result = await window.api.mr.reviewStatus()
        if (!cancelled) setReviewStatus(result)
      } catch {
        // Status dot is a nice-to-have -- a failed fetch just leaves the
        // last known state rather than surfacing an error anywhere.
      }
    }
    refresh()
    const interval = setInterval(refresh, FALLBACK_POLL_MS)
    const unsubscribe = window.api.mr.onRefresh(refresh)
    return () => {
      cancelled = true
      clearInterval(interval)
      unsubscribe()
    }
  }, [])

  useEffect(() => {
    if (activeTab !== 'mr-review') return
    window.api.mr
      .reviewStatus()
      .then(setReviewStatus)
      .catch(() => {})
  }, [activeTab])

  useEffect(() => {
    let cancelled = false
    function refreshHealthDot() {
      window.api.health
        .status()
        .then((result) => {
          if (!cancelled) setHealthStatus({ overall: result.overall, copy: result.copy })
        })
        .catch(() => {})
    }
    refreshHealthDot()
    const interval = setInterval(refreshHealthDot, 60_000)
    return () => {
      cancelled = true
      clearInterval(interval)
    }
  }, [])

  return (
    <div className="flex h-screen flex-col">
      <BootSequence onNavigate={({ tab, ...target }) => navigate(tab, target)} />
      <header className="titlebar flex shrink-0 flex-wrap items-center gap-x-1 gap-y-2 border-b border-neutral-800 px-6 pb-3 pt-12">
        <h1 className="mr-6 whitespace-nowrap text-sm font-semibold tracking-wide text-neutral-400">MARVIN METRICS</h1>
        <nav className="flex flex-wrap gap-1">
          {visibleTabs(support.role).map((tab) => {
            const { dot: mrDot, note: mrNote } = tab.id === 'mr-review' && reviewStatus ? reviewDotStatus(reviewStatus) : { dot: null, note: null }
            let healthDot = null, healthTitle = null
            if (tab.id === 'health' && healthStatus.overall) {
              const { stale, ago, old } = verdictAge(healthStatus.copy)
              healthDot = shownOverall(healthStatus.overall, healthStatus.copy)
              if (stale) {
                if (healthStatus.overall === 'red' || healthStatus.overall === 'yellow') {
                  // Preserve severity for red/yellow, append stale message with age
                  healthTitle = healthStatus.overall === 'red' ? 'Something is broken' : 'Degraded'
                  healthTitle += ` · ${old ?? 'stale'} · sweep hasn't run`
                } else {
                  // Stale and green: generic stale message without severity
                  healthTitle = `verdict is ${old ?? 'stale'} · sweep hasn't run`
                }
              } else {
                healthTitle = `Overall: ${healthStatus.overall}`
                if (ago) healthTitle += ` · ${ago}`
              }
            }
            const dot = tab.id === 'mr-review' ? mrDot : tab.id === 'health' ? healthDot : null
            const dotColorMap = tab.id === 'health' ? HEALTH_DOT_COLOR : DOT_COLOR
            const title = tab.id === 'mr-review' && dot ? (mrDot === 'grey' ? mrNote : `${STATUS_LABEL[dot]}${mrNote ? ` — ${mrNote}` : ''}`) : healthTitle
            return (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                title={title}
                className={`flex items-center gap-1.5 whitespace-nowrap rounded-md px-3 py-1.5 text-sm transition-colors ${
                  activeTab === tab.id
                    ? 'bg-neutral-800 text-white'
                    : 'text-neutral-400 hover:text-neutral-200'
                }`}
              >
                {dot && <span className={`h-2 w-2 shrink-0 rounded-full ${dotColorMap[dot]}`} />}
                {tab.label}
                {tab.id === 'workshop' && (neverRead || yourMove > 0) && (
                  <span className="rounded-full bg-amber-500 px-1.5 text-xs font-semibold text-black" title={neverRead ? 'Failed to load' : 'Your move'}>{neverRead ? '?' : yourMove}</span>
                )}
                {tab.id === 'support' && support.badge > 0 && (
                  <span className="rounded-full bg-red-600 px-1.5 text-xs font-semibold text-white">{support.badge}</span>
                )}
              </button>
            )
          })}
        </nav>
        <div className="ml-auto flex min-w-0 items-center gap-3">
          <MarvinButton />
          {support.role === 'helped' && <ItButton onOpen={(r) => navigate('support', { repo: r.repo, number: r.number })} />}
          <ActivityHover>
            <DispatchStatusBadge onClick={() => navigate('workshop')} />
          </ActivityHover>
        </div>
      </header>
      <main ref={main.ref} className="flex-1 overflow-auto">
        <ScrollArea value={main.area}>
          {activeTab === 'metrics' ? (
            <MetricsPage />
          ) : activeTab === 'mr-review' ? (
            <MrReview nav={nav} onOpenDocs={(projectId, path) => navigate('docs', { projectId, path })} onOpenBoard={(repo) => navigate('activity', { repo })} onOpenTicket={(repo, number) => openItem(repo, number, 'ticket')} />
          ) : activeTab === 'health' ? (
            <HealthDashboard nav={nav} onOpenTicket={(repo, number) => openItem(repo, number, 'ticket')} onOpenMr={openPrKey} />
          ) : activeTab === 'docs' ? (
            <DocsExplorer nav={nav} onOpenBoard={(repo) => navigate('activity', { repo })} onOpenTicket={(repo, number) => openItem(repo, number, 'ticket')} onOpenPr={(repo, number) => openItem(repo, number, 'pr')} />
          ) : activeTab === 'workshop' ? (
            <WorkshopTab feed={workshop} navigate={navigate} nav={nav} />
          ) : activeTab === 'support' ? (
            <SupportTab nav={nav} />
          ) : activeTab === 'portfolio' ? (
            <PortfolioHubGate />
          ) : (
            <ActivityBoard nav={nav} onOpenWorkshop={() => navigate('workshop')} onOpenMr={openPrKey} onOpenDocs={(projectId, path) => navigate('docs', { projectId, path })} onOpenTicket={(repo, number) => openItem(repo, number, 'ticket')} onOpenProject={(repo) => navigate('activity', { repo })} />
          )}
        </ScrollArea>
      </main>
    </div>
  )
}
