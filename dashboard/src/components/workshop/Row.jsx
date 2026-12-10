import { buildNow, durationText, stripFor } from '../../lib/next_step.js'
import { ApproveDenyActions } from '../MrReview.jsx'

const VERB_TONE = { stuck: 'text-red-400', yours: 'text-amber-400', marvin: 'text-sky-400', next: 'text-neutral-300', waiting: 'text-neutral-400' }
const BAR = { passed: 'bg-emerald-700', running: 'bg-sky-400', failed: 'bg-red-500', stalled: 'bg-amber-500', 'needs-rebase': 'bg-amber-500', skipped: 'bg-neutral-700', pending: 'bg-neutral-800' }

function Chip({ project }) {
  if (!project) return null
  return <span className="mr-1.5 inline-block rounded border border-neutral-700 px-1.5 text-[11px] leading-4 text-neutral-300">{project}</span>
}

const SAID_BY_VERB = /Decisions? (?:is|are) waiting for you|asks you to choose without options|your answers aren't built yet/
const queueReason = (pr) => (pr?.mergeQueue?.reason && !SAID_BY_VERB.test(pr.mergeQueue.reason) ? pr.mergeQueue.reason : null)

export function clock(ms, now = Date.now()) {
  if (ms == null) return null
  const d = new Date(ms)
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
  return d.toDateString() === new Date(now).toDateString() ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`
}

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
    if (item.type === 'ticket') parts.push('ticket', (item.step.verb === 'Give info' || /^Answer \d+ decision/.test(item.step.verb)) ? 'needs-info' : 'ready-for-human')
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

export function Row({ item, section, onOpen, reload, now }) {
  const strip = section === 'marvin' ? stripFor(item, now) : []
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
    <Wrapper {...wrapperProps} data-testid="now-row" data-section={section} data-key={item.key}
      className={`flex w-full min-w-0 flex-col gap-2 px-4 py-3 text-left hover:bg-white/[0.03] lg:flex-row lg:items-center lg:gap-0 ${isPrRow ? 'cursor-pointer' : ''}`}>
      <span className={`shrink-0 text-sm font-semibold lg:w-[164px] ${VERB_TONE[section]}`}>{leftLabel(item, section, now)}</span>
      <span className="flex w-full min-w-0 flex-1 items-center gap-4 lg:w-auto">
        <span className="min-w-0 flex-1">
          <span className="block break-words text-sm text-neutral-100 [overflow-wrap:anywhere]">{item.title}</span>
          <span className="mt-0.5 block break-words text-xs text-neutral-500 [overflow-wrap:anywhere]">
            <Chip project={item.project} />
            {metaFor(item, section, now).join(' · ')}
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
  )
}
