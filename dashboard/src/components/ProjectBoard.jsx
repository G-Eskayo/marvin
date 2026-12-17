import Decisions from './Decisions.jsx'
import { summarizeDecisions } from '../../webhook-server/decisions.js'
import { useEffect, useMemo, useState, useRef } from 'react'
import { cleanIpcError } from '../lib/ipcError.js'
import { projectIdOf } from '../lib/projects.js'
import { planInput } from '../lib/ticket_input.js'
import { parseHumanTask } from '../lib/human_task.js'
import { STAGE_LABEL, money, when } from '../lib/stage_strip.js'
import Markdown from './Markdown.jsx'
import IssueBody from './IssueBody.jsx'
import Related, { useRelated } from './Related.jsx'
import CompletedView from './CompletedView.jsx'
import { useScrollPlace, focusRow } from './ScrollPlaces.jsx'
import StageStrip from './StageStrip.jsx'
import { GoalHeader, useGoals } from './ProjectGoals.jsx'
import { ticketRepoOf } from '../lib/ticket_repo.js'
import { resolveRowAnchor } from '../lib/row_anchor.js'
import { BackButton, useBackShortcuts } from './BackControl.jsx'

// Backstop only: triggers (window.api.triggers) drive refreshes; a poll that
// finds a change no trigger announced is logged as a gap.
const REFRESH_MS = 60_000
const ARCHIVE_DAYS = 14 // must match ARCHIVE_AFTER_DAYS in electron/main/board.js

const COLUMN_STYLE = {
  backlog: 'border-neutral-700',
  ready: 'border-sky-700',
  blocked: 'border-red-700',
  progress: 'border-blue-600',
  review: 'border-amber-600',
  done: 'border-emerald-700'
}

export function PrChip({ pr, repo: boardRepo, onOpenMr }) {
  // A PR in another project's repo (it closes or is part of this ticket, marvin#1004) opens in its own repo.
  const repo = pr.repo || boardRepo
  return (
    <span
      role="button"
      tabIndex={0}
      title="Open in Workshop"
      onClick={(e) => {
        e.stopPropagation()
        onOpenMr?.(`${repo}#${pr.number}`)
      }}
      onKeyDown={(e) => e.key === 'Enter' && onOpenMr?.(`${repo}#${pr.number}`)}
      className="inline-flex items-center gap-1 rounded bg-amber-950 px-1.5 py-0.5 text-xs text-amber-300 hover:bg-amber-900"
    >
      PR {pr.repo ? `${pr.repo.split('/')[1]}#${pr.number}` : `#${pr.number}`}
      {pr.relation === 'part-of' ? ' · part of' : ''}
      {pr.isDraft ? ' · draft' : ''}
      {pr.hasDevEvidence ? ' · dev env ✓' : ' · no dev evidence'}
    </span>
  )
}

const TAG_STYLE = {
  type: 'bg-violet-950 text-violet-300',
  state: 'bg-neutral-800 text-neutral-400',
  claim: 'bg-sky-950 text-sky-300',
  priority: 'bg-orange-950 text-orange-300',
  other: 'bg-neutral-800 text-neutral-300'
}
// A state label that means "this needs somebody" should not look like furniture.
const tagClass = (t) => (t.name === 'needs-reengagement' || t.name === 'needs-info' ? 'bg-amber-950 text-amber-300' : TAG_STYLE[t.kind])

function Tag({ tag, active, onClick }) {
  return (
    <span
      role={onClick ? 'button' : undefined}
      onClick={
        onClick
          ? (e) => {
              e.stopPropagation()
              onClick(tag.name)
            }
          : undefined
      }
      className={`rounded px-1.5 py-0.5 text-[10px] ${tagClass(tag)} ${onClick ? 'cursor-pointer hover:brightness-125' : ''} ${active ? 'ring-1 ring-white/60' : ''}`}
    >
      {tag.name.startsWith('claimed:') ? `claimed · ${tag.name.slice(8)}` : tag.name}
    </span>
  )
}

// How old the board's data is. Columns are derived from live GitHub data; this says when it was last read.
function Freshness({ at }) {
  const [, tick] = useState(0)
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 30_000)
    return () => clearInterval(t)
  }, [])
  const mins = Math.max(0, Math.floor((Date.now() - Date.parse(at)) / 60_000))
  const text = mins < 1 ? 'just now' : mins === 1 ? '1 minute ago' : `${mins} minutes ago`
  return <p className={`mb-2 text-[11px] ${mins >= 10 ? 'text-amber-400' : 'text-neutral-600'}`}>Board data read {text}</p>
}

export function Card({ card, repo, onSelect, onOpenMr, activeTags, onTag }) {
  const [cardEvents, setCardEvents] = useState([])

  useEffect(() => {
    if (card.hasTimeline) {
      let ticketRepo
      try { ticketRepo = ticketRepoOf(card, repo) } catch { return }
      window.api.activity.timeline(card.number, ticketRepo).then(setCardEvents).catch(() => {})
    }
  }, [card.number, card.repo, repo, card.hasTimeline])

  return (
    <button
      onClick={() => onSelect(card)}
      data-row-key={card.number}
      className="w-full rounded-lg border border-neutral-800 bg-neutral-900 p-3 text-left transition-colors hover:border-neutral-600"
    >
      <p className="text-sm text-white">
        <span className="font-mono text-neutral-500">#{card.number}</span> {card.title}
        {card.repo && card.repo !== repo && (
          <span className="ml-2 rounded bg-neutral-800 px-1.5 py-0.5 font-mono text-[10px] text-neutral-400">
            {card.repo.split('/')[1]}
          </span>
        )}
      </p>
      <p className={`mt-1 text-xs ${card.reason && /fail|block|stale|no activity/i.test(card.reason) ? 'text-red-400' : 'text-neutral-500'}`}>{card.reason}</p>
      {cardEvents.length > 0 && <StageStrip events={cardEvents} />}
      <div className="mt-2 flex flex-wrap items-center gap-1">
        {card.owner === 'human' && <span className="rounded bg-sky-950 px-1.5 py-0.5 text-[10px] text-sky-300">needs you</span>}
        {card.progress && (
          <span
            className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${card.progress.done === card.progress.total ? 'bg-emerald-950 text-emerald-300' : 'bg-neutral-800 text-neutral-300'}`}
            title={`${card.progress.done} of ${card.progress.total} checklist items done`}
          >
            ☑ {card.progress.done}/{card.progress.total}
          </span>
        )}
        {card.tags.filter((t) => !(t.kind === 'state' && (t.name === 'ready-for-agent' || t.name === 'ready-for-human'))).map((t) => (
          <Tag key={t.name} tag={t} active={activeTags.has(t.name)} onClick={onTag} />
        ))}
        {card.evidence && (
          <span
            className={`rounded px-1.5 py-0.5 text-[10px] ${card.evidence.verdict === 'in-flight' ? 'bg-amber-950 text-amber-300' : 'bg-emerald-950 text-emerald-300'}`}
            title={card.evidence.items.map((e) => `${e.ref}: ${e.detail}`).join('\n')}
          >
            {card.evidence.verdict === 'in-flight' ? '⚠ work in flight' : '✓ commit mentions this'}
          </span>
        )}
        {card.blockedBy.map((n) => (
          <span key={n} className="rounded bg-red-950 px-1.5 py-0.5 font-mono text-[10px] text-red-300" title={`Blocked by #${n}`}>
            ⛔ #{n}
          </span>
        ))}
        {card.prs.map((pr) => (
          <PrChip key={`${pr.repo || ''}#${pr.number}`} pr={pr} repo={repo} onOpenMr={onOpenMr} />
        ))}
        {card.ageDays != null && card.closedAt == null && <span className="ml-auto text-[10px] text-neutral-600">{card.ageDays}d old</span>}
      </div>
    </button>
  )
}

export function Column({ column, repo, onSelect, onOpenMr, activeTags, onTag, onAllCompleted, onOpenWorkshop }) {
  const [showArchive, setShowArchive] = useState(false)
  const [showHold, setShowHold] = useState(false)
  const visible = column.cards.filter((c) => [...activeTags].every((t) => c.labels.includes(t)))
  const archive = column.archive || []
  const isBacklog = column.id === 'backlog'
  const openCards = isBacklog ? visible.filter((c) => !c.labels.includes('hold')) : visible
  const heldCards = isBacklog ? visible.filter((c) => c.labels.includes('hold')) : []
  return (
    <div className="flex w-72 shrink-0 flex-col">
      <div className={`mb-2 flex items-center justify-between border-b-2 pb-1 ${COLUMN_STYLE[column.id]}`}>
        <h3 className="text-xs font-medium uppercase tracking-wide text-neutral-300">{column.label}</h3>
        <span className="text-xs text-neutral-500">{activeTags.size ? `${visible.length} / ${column.cards.length}` : column.cards.length}</span>
      </div>
      {column.id === 'review' && column.cards.length > 0 && (
        <button onClick={() => onOpenWorkshop?.()} className="-mt-1 mb-2 text-left text-[11px] text-amber-300 hover:text-amber-200" title="These are the same PRs Workshop lists">
          {column.cards.length} waiting in Workshop →
        </button>
      )}
      <div className="flex flex-col gap-2">
        {openCards.map((card) => (
          <Card key={card.number} card={card} repo={repo} onSelect={onSelect} onOpenMr={onOpenMr} activeTags={activeTags} onTag={onTag} />
        ))}
        {openCards.length === 0 && heldCards.length === 0 && <p className="py-2 text-xs italic text-neutral-700">Nothing here</p>}
        {isBacklog && heldCards.length > 0 && (
          <div className="mt-2">
            <button onClick={() => setShowHold(!showHold)} className="text-xs text-neutral-500 hover:text-neutral-300">
              {showHold ? '▾' : '▸'} On hold · {heldCards.length}
            </button>
            {showHold && (
              <div className="mt-2 flex flex-col gap-1 opacity-70">
                {heldCards.map((card) => (
                  <div key={card.number} className="rounded border border-neutral-900 px-2 py-1">
                    <button onClick={() => onSelect(card)} className="truncate w-full text-left text-xs text-neutral-400 hover:text-neutral-300" title={card.title}>
                      <span className="font-mono text-neutral-600">#{card.number}</span> {card.title}
                    </button>
                    {card.revisit && (
                      <p className="mt-0.5 text-xs text-neutral-600">
                        Revisit by: {card.revisit.date}
                        {card.revisit.condition && ` — ${card.revisit.condition}`}
                      </p>
                    )}
                    {card.revisit === null && (
                      <p className="mt-0.5 text-xs text-amber-600">⚠ no revisit line set</p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {column.id === 'done' && (
          <button onClick={onAllCompleted} className="mt-1 text-left text-xs text-neutral-500 hover:text-neutral-300">
            All completed work →
          </button>
        )}
        {column.id === 'done' && archive.length > 0 && (
          <div className="mt-2">
            <button onClick={() => setShowArchive(!showArchive)} className="text-xs text-neutral-500 hover:text-neutral-300">
              {showArchive ? '▾' : '▸'} Archive · {archive.length} closed more than {ARCHIVE_DAYS} days ago
            </button>
            {showArchive && (
              <div className="mt-2 flex flex-col gap-1 opacity-70">
                {archive.map((card) => (
                  <button key={card.number} onClick={() => onSelect(card)} className="truncate rounded border border-neutral-900 px-2 py-1 text-left text-xs text-neutral-400 hover:border-neutral-700" title={card.title}>
                    <span className="font-mono text-neutral-600">#{card.number}</span> {card.title}
                    <span className="ml-1 text-neutral-700">{card.closedAt?.slice(0, 10)}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}


// The ticket's pipeline history, stage by stage (what the old standalone "Pipeline log" listed for all
// tickets at once): where it got to, where it failed, on which machine, and what it cost.
function PipelineHistory({ events, historyRef }) {
  const total = events.reduce((sum, e) => sum + (e.cost_usd || 0), 0)
  const last = events[events.length - 1]
  return (
    <div className="mt-4" ref={historyRef}>
      <div className="mb-1 flex items-baseline justify-between">
        <h3 className="text-xs uppercase tracking-wide text-neutral-500">Pipeline history</h3>
        <span className="font-mono text-xs text-neutral-400">
          now: {STAGE_LABEL[last.stage] || last.stage} ({last.status}) · total {money(total)}
        </span>
      </div>
      {events.map((e, i) => {
        const color = e.status === 'failed' ? 'text-red-400' : e.status === 'passed' ? 'text-emerald-400' : 'text-neutral-400'
        return (
          <div key={i} className="border-l-2 border-neutral-800 py-1.5 pl-4" data-stage={e.stage}>
            <p className={`text-sm font-medium ${color}`}>
              {STAGE_LABEL[e.stage] || e.stage} — {e.status}
            </p>
            {e.detail && <p className="mt-0.5 whitespace-pre-wrap font-mono text-xs text-neutral-500">{e.detail}</p>}
            <p className="mt-0.5 text-xs text-neutral-600">
              {when(e.timestamp)} · {e.machine}
              {e.cost_usd != null ? ` · ${money(e.cost_usd)}` : ''}
            </p>
          </div>
        )
      })}
    </div>
  )
}

function TicketDrilldown({ repo: boardRepo, card, boardCards, onBack, onOpenMr, onOpenDocs, onOpenTicket }) {
  // Everything about the ticket comes from the repo it lives in, which for a cross-project card is not the board's
  // (marvin#1446). The project context stays the board's.
  let repo = boardRepo
  let repoError = null
  try { repo = ticketRepoOf(card, boardRepo) } catch (e) { repoError = e.message }
  const [detail, setDetail] = useState(null)
  const [events, setEvents] = useState([])
  const [error, setError] = useState(null)
  const [ctx, setCtx] = useState(null)
  const historyRef = useRef(null)
  const rel = useRelated(() => window.api.relations.ticket(repo, card.number), [repo, card.number])
  const ticketDecisions = useMemo(() => (detail?.body ? summarizeDecisions(detail.body) : null), [detail?.body])
  // Titles of tickets on this board, so a "#123" in the body reads "#123 Title" with no extra lookup.
  // Keyed on the titles' text, not the board object: a poll that changes nothing must not re-render the body.
  const titlesKey = (boardCards || []).map((k) => `${k.number}\u0000${k.title}`).join('\u0001')
  const titles = useMemo(() => Object.fromEntries((boardCards || []).map((k) => [`${k.repo || boardRepo}#${k.number}`, k.title])), [titlesKey, boardRepo])
  const onLink = useMemo(() => (l) => (l.type === 'ticket' ? onOpenTicket?.(l.repo, l.number) : onOpenDocs?.(l.project, l.path)), [onOpenTicket, onOpenDocs])

  useBackShortcuts(onBack)

  useEffect(() => {
    window.api.relations.context(projectIdOf(boardRepo)).then(setCtx).catch(() => {})
  }, [boardRepo])

  useEffect(() => {
    if (repoError) return setError(repoError)
    window.api.boards
      .ticket(repo, card.number)
      .then(setDetail)
      .catch((e) => setError(cleanIpcError(e)))
    if (card.hasTimeline) window.api.activity.timeline(card.number, repo).then(setEvents).catch(() => {})
  }, [repo, repoError, card.number, card.hasTimeline])

  return (
    <div className="max-w-3xl p-6">
      <BackButton onBack={onBack} label="board" />
      <h2 className="text-lg font-semibold text-white">
        <span className="font-mono text-neutral-500">#{card.number}</span> {card.title}
      </h2>
      <p className="mt-1 text-sm text-neutral-400">{card.reason}</p>
      <div className="mt-2 flex flex-wrap gap-1">
        {card.labels.map((l) => (
          <span key={l} className="rounded bg-neutral-800 px-1.5 py-0.5 text-xs text-neutral-400">
            {l}
          </span>
        ))}
        {card.prs.map((pr) => (
          <PrChip key={`${pr.repo || ''}#${pr.number}`} pr={pr} repo={repo} onOpenMr={onOpenMr} />
        ))}
      </div>
      {error && <p className="mt-4 text-red-400">Failed to load ticket: {error}</p>}
      {detail && (
        <div className="mt-6">
          {/* Formatted for reading, not a text box (owner, 2026-10-09); the Decisions section is shown by <Decisions> below. */}
          <IssueBody body={detail.body} updatedAt={detail.updatedAt} ctx={ctx} titles={titles} stripDecisions={Boolean(ticketDecisions?.present)} onLink={onLink} />
        </div>
      )}
      {/* A ticket waiting on the owner's choices (needs-info) is answered here; all required answered moves it to ready-for-agent. */}
      {detail && ticketDecisions?.present && (
        <div className="mt-4">
          <Decisions
            key={JSON.stringify(ticketDecisions.questions)}
            repo={repo}
            number={card.number}
            decisions={ticketDecisions}
            onSubmitted={() => window.api.boards.ticket(repo, card.number).then(setDetail).catch(() => {})}
          />
        </div>
      )}
      {events.length > 0 && (
        <>
          <div className="mt-4">
            <h3 className="mb-2 text-xs uppercase tracking-wide text-neutral-500">Pipeline</h3>
            <StageStrip events={events} historyRef={historyRef} />
          </div>
          <PipelineHistory events={events} historyRef={historyRef} />
        </>
      )}
      <Related rel={rel} onTicket={onOpenTicket} onDoc={onOpenDocs} onPr={(r, n) => onOpenMr?.(`${r}#${n}`)} />
      {detail && labelsOf(detail, card).includes('ready-for-human') && <HumanTaskPanel body={detail.body} ctx={ctx} />}
      {detail && <TicketReply repo={repo} number={card.number} labels={labelsOf(detail, card)} sendBack={parseHumanTask(detail.body).fields['What to send back']} state={detail.state} onSent={() => window.api.boards.ticket(repo, card.number).then(setDetail).catch(() => {})} />}
      {detail?.comments?.length > 0 && (
        <div className="mt-4">
          <h3 className="mb-1 text-xs uppercase tracking-wide text-neutral-500">Comments ({detail.comments.length})</h3>
          {detail.comments.slice(-5).map((c, i) => (
            <div key={i} className="mb-3 border-l-2 border-neutral-800 pl-4">
              {(c.author || c.createdAt) && (
                <p className="mb-1 text-xs text-neutral-500">
                  {c.author?.login || c.author || ''}{c.createdAt ? ` · ${new Date(c.createdAt).toLocaleString()}` : ''}
                </p>
              )}
              <IssueBody body={c.body} ctx={ctx} titles={titles} compact stripDecisions={false} onLink={onLink} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// Across ALL projects: where reviews and decisions are waiting on you, so the right board is one click away
// (the PRs in MR Review belong to whichever project they came from, not necessarily the board you have open).
// A box to answer a ticket. What sending will do is shown BEFORE you send (same rules the main process applies).
export const labelsOf = (detail, card) => detail.labels?.map((l) => l.name) || card.labels

// A ticket marked for the owner says exactly what to do, where, how and what to send back: shown first. If it does not,
// that is said plainly instead of leaving the question to a chat.
export function HumanTaskPanel({ body, ctx }) {
  const t = parseHumanTask(body)
  if (!t.found || t.missing.length > 0) {
    return (
      <div className="mt-4 rounded border border-red-900 bg-red-950/40 p-3 text-sm text-red-200">
        <p className="font-semibold">This ticket is marked for you, but it does not say exactly what to do.</p>
        <p className="mt-1 text-xs">{t.found ? `Missing: ${t.missing.join(', ')}.` : 'It has no "Your task" section.'} It should say what is needed from you, where, how to do it, and what to send back. Ask for it to be added before spending time on it.</p>
      </div>
    )
  }
  return (
    <div className="mt-4 rounded border border-amber-800 bg-amber-950/30 p-3 text-sm">
      <h3 className="mb-2 text-xs uppercase tracking-wide text-amber-300">What you need to do</h3>
      {['What I need from you', 'Where', 'How', 'What to send back'].map((f) => (
        <div key={f} className="mb-2">
          <p className="text-xs font-semibold text-amber-200">{f}</p>
          <Markdown content={t.fields[f]} ctx={ctx} />
        </div>
      ))}
    </div>
  )
}

export function TicketReply({ repo, number, labels, state, sendBack, onSent }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  const plan = planInput(labels, state)
  const send = async () => {
    setBusy(true); setError(null); setResult(null)
    try {
      const r = await window.api.boards.input(repo, number, text)
      setResult(r); setText(''); onSent?.()
    } catch (e) {
      setError(cleanIpcError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="mt-4 rounded border border-neutral-800 p-3">
      <h3 className="mb-1 text-xs uppercase tracking-wide text-neutral-500">Reply</h3>
      <p className={`mb-2 text-xs ${plan.requeue ? 'text-amber-300' : 'text-neutral-500'}`}>{plan.effect}</p>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={4}
        placeholder={sendBack ? `Send back: ${sendBack}`.slice(0, 160) : 'Your answer, decision or instruction for this ticket'}
        className="w-full rounded border border-neutral-700 bg-neutral-950 p-2 text-sm text-neutral-200 outline-none focus:border-blue-600"
      />
      <div className="mt-2 flex items-center gap-3">
        <button onClick={send} disabled={busy || !text.trim()} className="rounded bg-blue-700 px-3 py-1 text-sm text-white disabled:opacity-40">
          {busy ? 'Sending…' : plan.requeue ? 'Send and put back in the queue' : 'Send comment'}
        </button>
        {result && <span className="text-xs text-green-400">{result.requeued ? 'Sent. The ticket is back in the queue.' : 'Comment posted.'}</span>}
        {result?.warning && <span className="text-xs text-amber-300">{result.warning}</span>}
        {error && <span className="text-xs text-red-400">{error}</span>}
      </div>
    </div>
  )
}

export function WaitingOnYou({ boards, onPick, onOpenMr, refreshKey, onOpenWorkshop }) {
  const [overview, setOverview] = useState(null)
  useEffect(() => {
    const load = () => window.api.activity.overview().then(setOverview).catch(() => {})
    load()
    const off = window.api.triggers.on((t) => (t.topic === 'activity' || t.topic === 'mr') && load())
    return off
  }, [refreshKey])
  if (!overview) return null
  const rows = (boards || [])
    .map((b) => ({ b, o: overview[b.repo] }))
    .filter(({ o }) => o && (o.review || o.needsYou))
  if (rows.length === 0) return null
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
      <span className="text-neutral-500">Waiting on you</span>
      {rows.map(({ b, o }) => (
        <button key={b.repo} onClick={() => onPick(b.repo)} className="rounded border border-neutral-800 px-2 py-1 text-neutral-300 hover:border-neutral-600">
          {b.name}
          {o.review > 0 && <span className="ml-2 text-amber-300">{o.review} in review</span>}
          {o.needsYou > 0 && <span className="ml-2 text-sky-300">{o.needsYou} need you</span>}
        </button>
      ))}
      <button onClick={() => onOpenWorkshop?.()} className="text-neutral-500 hover:text-neutral-200">
        Workshop →
      </button>
    </div>
  )
}

// Cross-project tickets tallied by project: folded row with counts, linking to each project's board.
function OtherProjects({ otherProjects, boards, onPick }) {
  if (!otherProjects || otherProjects.length === 0) return null
  return (
    <div className="mb-3 flex flex-wrap items-center gap-1">
      <span className="mr-1 text-[11px] text-neutral-600">Tickets from other projects</span>
      {otherProjects.map(({ projectId, count, repo }) => {
        const board = boards?.find((b) => b.repo === repo)
        const repoName = repo ? repo.split('/')[1] : projectId
        if (board) {
          return (
            <button
              key={projectId}
              onClick={() => onPick?.(repo)}
              className="rounded border border-neutral-800 px-2 py-1 text-xs text-neutral-400 hover:text-neutral-200"
            >
              {board.name} ({count}) →
            </button>
          )
        }
        return (
          <span key={projectId} className="rounded px-2 py-1 text-xs text-neutral-600">
            {repoName} ({count})
          </span>
        )
      })}
    </div>
  )
}

// Every tag on the board with how many cards carry it; click to filter (all selected tags must match).
function TagBar({ board, activeTags, onTag, onClear }) {
  const counts = new Map()
  for (const c of board.columns) for (const card of c.cards) for (const t of card.tags) counts.set(t.name, { tag: t, n: (counts.get(t.name)?.n || 0) + 1 })
  const tags = [...counts.values()].filter(({ tag }) => tag.kind !== 'claim').sort((a, b) => b.n - a.n)
  if (tags.length === 0) return null
  return (
    <div className="mb-3 flex flex-wrap items-center gap-1">
      <span className="mr-1 text-[11px] text-neutral-600">Filter by tag</span>
      {tags.map(({ tag, n }) => (
        <button key={tag.name} onClick={() => onTag(tag.name)} className={`rounded px-1.5 py-0.5 text-[10px] ${tagClass(tag)} ${activeTags.has(tag.name) ? 'ring-1 ring-white/60' : 'opacity-80 hover:opacity-100'}`}>
          {tag.name} · {n}
        </button>
      ))}
      {activeTags.size > 0 && (
        <button onClick={onClear} className="ml-2 text-[11px] text-neutral-400 hover:text-white">
          clear
        </button>
      )}
    </div>
  )
}

export default function ProjectBoard({ onOpenMr, onOpenDocs, onOpenTicket, onOpenWorkshop, nav }) {
  const [boards, setBoards] = useState(null)
  const [repo, setRepo] = useState(null)
  const [board, setBoard] = useState(null)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)
  const [anchor, setAnchor] = useState(null) // { key, index } for back navigation
  const [activeTags, setActiveTags] = useState(new Set())
  const [view, setView] = useState('board') // 'board' | 'completed'
  const goals = useGoals()
  const toggleTag = (name) =>
    setActiveTags((cur) => {
      const next = new Set(cur)
      next.has(name) ? next.delete(name) : next.add(name)
      return next
    })

  useEffect(() => {
    window.api.boards
      .list()
      .then((list) => {
        setBoards(list)
        setRepo((cur) => cur || list[0]?.repo || null)
      })
      .catch((e) => setError(cleanIpcError(e)))
  }, [])

  // Deep link from Docs / MR Review: show that project's board (once per navigation).
  const [pendingTicket, setPendingTicket] = useState(null)
  useEffect(() => {
    if (nav?.tab === 'activity' && nav.repo) {
      setRepo(nav.repo)
      setSelected(null)
      setView('board')
      setPendingTicket(nav.ticketNumber || null)
    }
  }, [nav?.at])

  const cardFor = (number) =>
    board?.columns.flatMap((c) => [...c.cards, ...(c.archive || [])]).find((k) => k.number === number) || {
      number,
      title: `#${number}`,
      labels: [],
      tags: [],
      prs: [],
      blockedBy: [],
      reason: '',
      hasTimeline: false,
      repo
    }

  const allCards = useMemo(() => board?.columns.flatMap((c) => [...c.cards, ...(c.archive || [])]) || [], [board])

  // Open a ticket from a link: same project stays here, another project goes through the app's navigation.
  const openTicket = (r, n) => {
    if (r === repo) {
      const card = cardFor(n)
      const index = allCards.findIndex((c) => c.number === card.number)
      setAnchor({ key: card.number, index: index >= 0 ? index : 0 })
      setSelected(card)
    } else {
      onOpenTicket?.(r, n)
    }
  }

  const handleSelectCard = (card) => {
    const index = allCards.findIndex((c) => c.number === card.number)
    setAnchor({ key: card.number, index: index >= 0 ? index : 0 })
    setSelected(card)
  }

  // A deep link names a ticket: show it once its board has loaded.
  useEffect(() => {
    if (pendingTicket && board) {
      const card = cardFor(pendingTicket)
      const index = allCards.findIndex((c) => c.number === card.number)
      setAnchor({ key: card.number, index: index >= 0 ? index : 0 })
      setSelected(card)
      setPendingTicket(null)
    }
  }, [pendingTicket, board])

  useEffect(() => {
    if (!repo) return
    let live = true
    // source tells the coverage guard whether a trigger or the backstop poll asked.
    const load = (source) =>
      window.api.boards
        .load(repo, source)
        .then((b) => live && (setBoard(b), setError(null)))
        .catch((e) => live && setError(cleanIpcError(e)))
    setBoard(null)
    load('initial')
    const id = setInterval(() => load('poll'), REFRESH_MS)
    const off = window.api.triggers.on((t) => t.topic === 'activity' && load('trigger'))
    return () => {
      live = false
      clearInterval(id)
      off()
    }
  }, [repo])

  // Each board keeps its place; a ticket opens at its top and Back returns to the card you clicked (#755).
  useScrollPlace('activity-board', selected ? `ticket:${repo}#${selected.number}` : `${repo}|${view}`)

  // After the board re-renders (the TicketDrilldown unmounts and cards are mounted), focus the row.
  useEffect(() => {
    if (!selected && anchor) {
      const resolved = resolveRowAnchor(allCards, anchor ?? {}, (card) => card.number)
      if (resolved) focusRow(document, 'data-row-key', resolved.number)
    }
  }, [selected, allCards, anchor])

  if (boards === null && !error) return <div className="p-6 text-neutral-500">Loading…</div>
  if (boards && boards.length === 0) {
    return (
      <div className="flex h-64 flex-col items-center justify-center gap-2 text-center text-neutral-500">
        <p className="text-lg font-medium text-neutral-300">No project boards yet</p>
        <p className="max-w-md text-sm">A board appears when MARVIN starts working on a project (or run board_registry.py ensure owner/repo).</p>
      </div>
    )
  }
  const current = boards?.find((b) => b.repo === repo)
  const boardIsEmpty = board && board.columns.every((c) => c.cards.length === 0 && !(c.archive || []).length)

  if (selected) {
    const handleBack = () => {
      setSelected(null)
    }
    return <TicketDrilldown repo={repo} card={selected} boardCards={allCards} onBack={handleBack} onOpenMr={onOpenMr} onOpenDocs={onOpenDocs} onOpenTicket={openTicket} />
  }

  return (
    <div className="p-6">
      <WaitingOnYou boards={boards} onPick={(r) => { setRepo(r); setView('board'); setSelected(null) }} onOpenMr={onOpenMr} refreshKey={repo} onOpenWorkshop={onOpenWorkshop} />
      {/* One way to switch projects: the cards on the Activity home ("← All projects"). This header only says which
          board this is (2026-10-09, Gil: the pills here duplicated the cards). */}
      <div className="mb-4 flex flex-wrap items-baseline gap-3">
        <h2 className="text-xl font-semibold text-white">{current?.name || repo?.split('/')[1] || 'Project'}</h2>
        {current?.status && current.status !== 'active' && (
          <span className="rounded-full border border-neutral-800 px-2 py-0.5 text-xs text-neutral-500">{current.status}</span>
        )}
        {current?.due && (
          <span className={`ml-auto text-xs ${current.dueHard ? 'text-amber-400' : 'text-neutral-500'}`}>
            {current.dueHard ? 'Hard' : 'Soft'} due {current.due}
          </span>
        )}
      </div>
      <GoalHeader goal={goals?.find((g) => g.repo === repo) || null} />
      <div className="mb-3 flex gap-1">
        {[['board', 'Board'], ['completed', 'Completed']].map(([id, label]) => (
          <button
            key={id}
            onClick={() => setView(id)}
            className={`rounded px-3 py-1 text-xs ${view === id ? 'bg-neutral-800 text-white' : 'text-neutral-500 hover:text-neutral-300'}`}
          >
            {label}
          </button>
        ))}
      </div>
      {view === 'completed' && repo && <CompletedView
          repo={repo}
          onSelect={(item) =>
            // a completed item is a finished card: give the drill-down the same shape a board card has
            setSelected({
              number: item.number,
              title: item.title,
              labels: item.labels,
              tags: item.tags,
              blockedBy: [],
              reason: `Completed ${item.closedAt?.slice(0, 10) || ''}${item.tookDays != null ? `, took ${item.tookDays} days` : ''}`,
              prs: item.pr ? [{ number: item.pr.number, title: item.pr.title, url: item.pr.url, isDraft: false, hasDevEvidence: false }] : [],
              hasTimeline: repo === 'G-Eskayo/marvin',
              closedAt: item.closedAt
            })
          }
        />}
      {error && <p className="mb-3 text-red-400">{error}</p>}
      {view === 'board' && !board && !error && <p className="text-neutral-500">Loading {repo}…</p>}
      {view === 'board' && boardIsEmpty && (
        <p className="mb-3 rounded border border-neutral-800 bg-neutral-900 p-3 text-sm text-neutral-400">
          No tickets yet for this project. File them with <code className="text-neutral-200">/to-issues</code> and they appear here by themselves.
        </p>
      )}
      {view === 'board' && board?.fetchedAt && <Freshness at={board.fetchedAt} />}
      {view === 'board' && board && <OtherProjects otherProjects={board.otherProjects} boards={boards} onPick={(r) => { setRepo(r); setView('board'); setSelected(null) }} />}
      {view === 'board' && board && <TagBar board={board} activeTags={activeTags} onTag={toggleTag} onClear={() => setActiveTags(new Set())} />}
      {view === 'board' && board && (
        <div className="flex gap-4 overflow-x-auto pb-4">
          {board.columns.map((c) => (
            <Column key={c.id} column={c} repo={repo} onSelect={handleSelectCard} onOpenMr={onOpenMr} activeTags={activeTags} onTag={toggleTag} onAllCompleted={() => setView('completed')} onOpenWorkshop={onOpenWorkshop} />
          ))}
        </div>
      )}
    </div>
  )
}
