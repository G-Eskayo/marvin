import { useEffect, useState } from 'react'
import { useScrollPlace } from './ScrollPlaces.jsx'
import ProjectBoard from './ProjectBoard.jsx'
import DashboardHome from './DashboardHome.jsx'
import ActivityBanner from './ActivityBanner.jsx'
import NextUpQueue from './NextUpQueue.jsx'
import ProjectsProgressView from './ProjectGoals.jsx'

// The Activity tab is the project boards. Device columns and chat helpers are in Health and Workshop respectively.
export default function ActivityBoard({ onOpenMr, onOpenDocs, onOpenTicket, onOpenProject, onOpenWorkshop, nav }) {
  const [view, setView] = useState('home')
  useScrollPlace('activity-view', view) // the projects home and the board each keep their place (#755)

  useEffect(() => {
    if (nav?.tab === 'activity' && nav.repo) {
      setView('board')
    }
  }, [nav?.at])

  return (
    <>
      <ActivityBanner />
      <NextUpQueue onOpenTicket={onOpenTicket} />
      {view === 'home' ? (
        <>
          <ProjectsProgressView onOpen={onOpenProject} />
          <DashboardHome onOpenProject={onOpenProject} onOpenTicket={onOpenTicket} />
        </>
      ) : (
        <>
          <button onClick={() => setView('home')} className="mb-4 ml-6 text-sm text-neutral-400 hover:text-neutral-200">
            ← All projects
          </button>
          <ProjectBoard onOpenMr={onOpenMr} onOpenDocs={onOpenDocs} onOpenTicket={onOpenTicket} onOpenWorkshop={onOpenWorkshop} nav={nav} />
        </>
      )}
    </>
  )
}
