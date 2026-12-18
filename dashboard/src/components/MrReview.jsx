import MrHistory from './MrHistory.jsx'
import { prFetchBanner } from '../lib/pr_fetch_status.js'
import { withLastGood, savedOpenPrs } from '../lib/last_good_prs.js'
import { cleanIpcError } from '../lib/ipcError.js'
import { useEffect, useRef, useState } from 'react'
import ProposalsSection from './ProposalsSection.jsx'
import { toggleLabel } from '../lib/proposals_view.js'
import { describePrState, queueLineFor } from '../lib/prState.js'
import StageStrip from './StageStrip.jsx'
import MrDetail from './MrDetail.jsx'
import { useScrollPlace } from './ScrollPlaces.jsx'
import CheckProgress from './CheckProgress.jsx'
import MergeProgress from './MergeProgress.jsx'
import { opForHead } from '../lib/merge_progress.js'
import { displayTitle } from '../lib/pr_title.js'
import { useMergeMotion, MotionSlot, MotionChip, AwayNote } from './MergeMotion.jsx'
import { BLUE } from '../lib/merge_motion.js'
import { groupPrs, allView, projectOfPr, openLede, helperNames, helperFor, isCollapsed, toggleCollapsed, placeValue } from '../lib/mr_groups.js'
import { readSaved, writeSaved } from '../lib/saved_state.js'
import { GroupingToggle, ProjectGroup, HelperChip } from './MrGroups.jsx'
import { nameOf } from '../lib/project_names.js'

const MR_LIST_REFRESH_MS = 120000
// By project's collapse choices (marvin#848): kept in saved state; before you choose, groups with nothing for you start
// collapsed (the owner's "collapse" answer on #767).
const COLLAPSED_KEY = 'mr-groups-collapsed'
const COLLAPSE_RULE = { rule: 'quiet' }
const projectIdOfCard = (pr, projects) => projectOfPr(pr, projects).id

function EmptyState() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-neutral-500">
      <p className="text-lg font-medium text-neutral-300">No MRs waiting on you</p>
      <p className="max-w-md text-sm">Every open PR on the repo shows up here — there just aren't any open right now.</p>
    </div>
  )
}

function VerdictBadge({ verdict }) {
  if (!verdict) return null
  const good = verdict.toLowerCase().includes('improve')
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${
        good ? 'bg-green-950 text-green-400' : 'bg-amber-950 text-amber-400'
      }`}
    >
      {verdict}
    </span>
  )
}

// Row-glyph text representation of evidence/verdict, for the meta line in Now view.
export function verdictGlyph(pr) {
  if (!pr?.evidence) return null
  const { subsystem, verdict } = pr.evidence
  if (!subsystem && !verdict) return null
  if (!verdict) return subsystem
  if (typeof verdict !== 'string') return null
  const short = verdict.toLowerCase() === 'improved' ? '✓' : '⚠'
  return `${short} ${verdict}`
}

// Exported so MrDetail.jsx can render the same table without duplicating it.
export function EvidenceTable({ metrics }) {
  if (metrics.length === 0) {
    return <p className="text-sm text-neutral-500">No metrics table attached.</p>
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-neutral-500">
            <th className="pb-1 pr-4 font-normal">Metric</th>
            <th className="pb-1 pr-4 font-normal">Baseline</th>
            <th className="pb-1 pr-4 font-normal">Current</th>
            <th className="pb-1 font-normal">Delta</th>
          </tr>
        </thead>
        <tbody className="font-mono text-neutral-200">
          {metrics.map((m) => (
            <tr key={m.name}>
              <td className="pr-4 py-0.5">{m.name}</td>
              <td className="pr-4 py-0.5 text-neutral-400">{m.baseline}</td>
              <td className="pr-4 py-0.5">{m.current}</td>
              <td className={`py-0.5 ${m.direction === 'up' ? 'text-green-400' : 'text-amber-400'}`}>{m.delta}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ADR 0025's fixed reason taxonomy -- expected to need revisiting once real
// denials start happening, per that ADR's own "Consequences" section.
const DENY_REASONS = [
  'Design/requirements mismatch',
  'Insufficient tests',
  'Evidence missing',
  'Regression/quality'
]

function DenyModal({ pr, onClose, onDenied }) {
  const [selected, setSelected] = useState([])
  const [comment, setComment] = useState('')
  const [status, setStatus] = useState('idle') // idle | sending | error
  const [errorMessage, setErrorMessage] = useState(null)

  function toggleReason(reason) {
    setSelected((prev) => (prev.includes(reason) ? prev.filter((r) => r !== reason) : [...prev, reason]))
  }

  async function handleAction(action) {
    setStatus('sending')
    setErrorMessage(null)
    try {
      const result = await window.api.mr.deny({
        number: pr.number,
        url: pr.url,
        ticketNumber: pr.ticketNumber,
        action,
        reasons: selected,
        comment
      })
      if (result.cancelled) {
        // Another window/tab is already merging this PR: show that, don't reset the button.
        setStatus(result.alreadyMerging ? 'approving' : 'idle')
        return
      }
      onDenied(pr.number)
    } catch (err) {
      setStatus('error')
      setErrorMessage(String(err))
    }
  }

  return (
    <div className="fixed inset-0 z-10 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-md rounded-lg border border-neutral-800 bg-neutral-900 p-5">
        <h3 className="mb-1 font-mono text-sm font-semibold text-white">
          Deny #{pr.number} — {pr.title}
        </h3>
        <p className="mb-3 text-xs text-neutral-500">
          Send feedback tags the ticket for a future re-engagement pass. Drop entirely closes the PR and ticket
          with no re-engagement expected.
        </p>
        <div className="mb-3 flex flex-col gap-1.5">
          {DENY_REASONS.map((reason) => (
            <label key={reason} className="flex items-center gap-2 text-sm text-neutral-300">
              <input type="checkbox" checked={selected.includes(reason)} onChange={() => toggleReason(reason)} />
              {reason}
            </label>
          ))}
        </div>
        <textarea
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="Optional free-text comment"
          rows={3}
          className="mb-3 w-full rounded-md border border-neutral-800 bg-neutral-950 p-2 text-sm text-neutral-200 placeholder:text-neutral-600"
        />
        {status === 'error' && <p className="mb-2 text-sm text-red-400">Failed: {errorMessage}</p>}
        <div className="flex items-center justify-end gap-2">
          <button
            onClick={onClose}
            disabled={status === 'sending'}
            className="rounded-md px-3 py-1.5 text-sm text-neutral-400 transition-colors hover:text-neutral-200 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            onClick={() => handleAction('drop')}
            disabled={status === 'sending'}
            className="rounded-md bg-red-950 px-3 py-1.5 text-sm font-medium text-red-300 transition-colors hover:bg-red-900 disabled:opacity-50"
          >
            Drop Entirely
          </button>
          <button
            onClick={() => handleAction('send_feedback')}
            disabled={status === 'sending'}
            className="rounded-md bg-amber-700 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-amber-600 disabled:opacity-50"
          >
            {status === 'sending' ? 'Sending…' : 'Send Feedback'}
          </button>
        </div>
      </div>
    </div>
  )
}

// Inside an MR when it merges (the owner's round-1 answer on #761): nothing throws you out; the buttons give way to
// this line, with one soft blue glow, and the card's sweep plays when you go back to the list.
function MergedLine({ pr, at, elsewhere }) {
  const ref = useRef(null)
  useEffect(() => {
    if (!ref.current || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return undefined
    const glow = ref.current.animate?.([{ boxShadow: '0 0 0 0 rgba(102, 175, 233, 0)' }, { boxShadow: `0 0 16px 2px ${BLUE.halo}` }, { boxShadow: '0 0 0 0 rgba(102, 175, 233, 0)' }], { duration: 900, easing: 'ease-in-out' })
    return () => glow?.cancel()
  }, [])
  const time = at ? new Date(at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : null
  return (
    <p ref={ref} data-merged-line className="max-w-xs rounded-lg border px-3 py-2 text-right text-sm text-neutral-200" style={{ borderColor: BLUE.core }}>
      <b className="font-medium" style={{ color: BLUE.core }}>✓ Merged</b> into {pr.baseRefName || 'main'}{time ? ` at ${time}` : ''}{elsewhere ? ' on GitHub' : ' by you'}. It leaves the Open list when you go back.
    </p>
  )
}

// Shared by PrCard (the list row) and MrDetail (the deep-dive page) so
// approve/deny behave and look identical in both places, per Gil's
// request -- one implementation, not a second copy that could drift.
const REWORK_TONE = {
  running: 'border-blue-800 text-blue-300',
  queued: 'border-amber-800 text-amber-300',
  paused: 'border-red-800 text-red-300',
  'needs-person': 'border-red-800 text-red-300',
  held: 'border-neutral-700 text-neutral-300',
  blocked: 'border-amber-800 text-amber-300',
  'not-queued': 'border-red-800 text-red-300'
}

// What a card's merge is doing, from the main process's op (marvin#568): the status this card shows, its message, and
// the stage-by-stage progress. Exported for the tests.
export function statusFromOp(m) {
  if (!m || !m.state || m.state === 'idle') return { status: 'idle', errorMessage: null, progress: null }
  if (m.state === 'merging') return { status: 'approving', errorMessage: m.notice || null, progress: m.progress || null }
  // marvin#940: merged on a backup Mac: which one, and the OS flag when its tests ran on another OS.
  if (m.state === 'merged' && m.mergedOn && !m.elsewhere) return { status: 'merged', errorMessage: m.note || null, progress: m.progress || null, machine: m.mergedOn }
  if (m.state === 'merged') return { status: 'merged', errorMessage: m.elsewhere ? m.reason || 'Merged on GitHub' : null, progress: m.progress || null }
  return { status: m.state, errorMessage: m.reason || null, progress: m.progress || null, machine: m.machine || null }
}
const MERGE_STATUSES = new Set(['approving', 'error', 'reengaged', 'interrupted', 'merged', 'queued', 'waiting-memory'])

export function ApproveDenyActions({ pr, onApproved, onDenied, inDetail = false }) {
  const [status, setStatus] = useState('idle') // idle | approving | error | reengaged | interrupted | merged | queued | waiting-memory
  const [errorMessage, setErrorMessage] = useState(null)
  const [showDenyModal, setShowDenyModal] = useState(false)
  const [clearing, setClearing] = useState(null) // null | 'confirm' | 'working' | 'done' | { failed }
  const [optionsAsk, setOptionsAsk] = useState(null) // null | 'working' | 'done' | { failed }
  const [labelledAnswer, setLabelledAnswer] = useState(null) // null | 'picking' | 'working' | 'done' | { failed }
  const [progress, setProgress] = useState(null) // the merge's stages (marvin#568)
  const [mergedAt, setMergedAt] = useState(null) // when GitHub confirmed it (the merged line inside an MR, #838)
  const [machine, setMachine] = useState(null) // the Mac an approval waits on for memory (marvin#940)

  // The merge runs in the main process, so this button can be unmounted (you navigate away) and remounted mid-merge.
  // One read when the card mounts (or the PR's head changes) picks up a merge already running; after that every
  // change is pushed (mr:mergeEvent), never re-read on a timer (marvin#568, CONTEXT "Triggers over polling").
  useEffect(() => {
    let cancelled = false
    let pushed = false
    const apply = (m) => {
      const v = statusFromOp(m)
      setProgress(v.progress)
      if (v.status === 'merged') setMergedAt((t) => t ?? m.at ?? Date.now())
      if (v.status === 'idle') {
        // Nothing running, or the last failure was on an older commit than this PR's head (a fix was pushed).
        setStatus((s) => (MERGE_STATUSES.has(s) ? 'idle' : s))
        setErrorMessage(null)
      } else {
        setStatus(v.status)
        setErrorMessage(v.errorMessage)
        setMachine(v.machine || null)
      }
    }
    const off = window.api.mr.onMergeEvent?.((url, op) => {
      if (cancelled || url !== pr.url) return
      pushed = true
      apply(opForHead(op, pr.headRefOid))
    })
    window.api.mr.mergeState(pr.url, pr.headRefOid)
      .then((m) => { if (!cancelled && !pushed) apply(m) }) // a push that arrived first is newer than this read
      .catch(() => { /* keep whatever this component already knows */ })
    return () => { cancelled = true; off?.() }
  }, [pr.url, pr.headRefOid])

  async function handleApprove() {
    setStatus('approving')
    setErrorMessage(null)
    try {
      const result = await window.api.mr.approve({ number: pr.number, url: pr.url, head: pr.headRefOid })
      if (result.cancelled) {
        if (!result.alreadyMerging) setStatus('idle')
        return
      }
      // marvin#231: in the merge queue on the merge Mac; it merges by itself in its turn. The list is read again, so the
      // card shows its place from the queue.
      if (result.mergeQueued) {
        setStatus('idle')
        onApproved?.(null)
        return
      }
      // No Mac could take it (marvin#762): it is saved and merges by itself when one comes back.
      if (result.queued) {
        setStatus('queued')
        setErrorMessage(result.reason)
        return
      }
      // The merge Mac refused it for memory and queued it (marvin#940): it merges there by itself, no second click.
      if (result.waitingMemory) {
        setStatus('waiting-memory')
        setErrorMessage(result.reason)
        setMachine(result.machineLabel || null)
        return
      }
      // The webhook went away mid-merge (marvin#568): say so now; Approve again is safe.
      if (result.interrupted) {
        setStatus('interrupted')
        setErrorMessage(result.reason)
        return
      }
      // G-Eskayo/marvin#91's merge-time gate: a rebase or retest failure
      // blocks the merge and routes to re-engagement instead -- a real
      // outcome the user needs to see, not the same thing as onApproved's
      // "it merged" path, and not a tooling failure either.
      if (result.reengaged) {
        setStatus('reengaged')
        setErrorMessage(result.reason)
        return
      }
      setStatus('merged')
      setMergedAt((t) => t ?? Date.now())
      onApproved(pr.number)
    } catch (err) {
      setStatus('error')
      setErrorMessage(cleanIpcError(err))
    }
  }

  if (pr.canMerge === false) {
    // The merge gate runs marvin's own tests, so other projects' PRs are reviewed on GitHub.
    return (
      <div className="flex shrink-0 flex-col items-end gap-1 text-right">
        <a href={pr.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()} className="rounded-md border border-neutral-700 px-4 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800">
          Review on GitHub ↗
        </a>
        <p className="max-w-[16rem] text-xs text-neutral-600">{pr.readOnlyReason || `Merging ${pr.projectName || pr.repo.split('/')[1]} from here isn't set up: its project profile hasn't opted in (merge_from_dashboard).`}</p>
      </div>
    )
  }

  const view = describePrState(pr, { status, errorMessage, progress: !!progress, machine })
  const TONE = { ready: 'text-emerald-400', wait: 'text-amber-400', blocked: 'text-red-400', working: 'text-blue-400' }

  // "Too vague: needs options" (2026-10-09): one click asks the author to restate the questions as a Decisions section.
  async function sendBackForOptions() {
    setOptionsAsk('working')
    try {
      await window.api.mr.sendBackForOptions({ url: pr.url, ticketNumber: pr.ticketNumber ?? pr.ticketRef ?? null, reasons: pr.vague?.reasons || pr.decisions?.problems || [] })
      setOptionsAsk('done')
    } catch (err) {
      setOptionsAsk({ failed: cleanIpcError(err) })
    }
  }

  async function clearSentBack() {
    setClearing('working')
    try {
      const r = await window.api.mr.clearSentBack(pr.url)
      if (r.cleared) { setClearing('done'); onApproved?.(null) } // refresh the list: the PR is no longer sent back
      else { setClearing({ failed: r.reason }) }
    } catch (err) {
      setClearing({ failed: cleanIpcError(err) })
    }
  }

  async function answerLabelledOption(choice) {
    setLabelledAnswer('working')
    try {
      await window.api.decisions.answerLabelledOptions({ repo: pr.repo, number: pr.number, choice })
      setLabelledAnswer('done')
      onApproved?.(null) // refresh: Decisions are now answered
    } catch (err) {
      setLabelledAnswer({ failed: cleanIpcError(err) })
    }
  }

  return (
    <div className="ml-auto flex shrink-0 flex-col items-end gap-1" data-state={view.kind}>
      {view.approve !== 'hidden' || view.deny !== 'hidden' ? (
        <div className="flex gap-2">
          {view.deny !== 'hidden' && (
            <button
              onClick={() => setShowDenyModal(true)}
              disabled={view.deny === 'disabled'}
              className="rounded-md border border-neutral-700 px-4 py-1.5 text-sm font-medium text-neutral-300 transition-colors hover:bg-neutral-800 disabled:opacity-50"
            >
              Deny
            </button>
          )}
          {view.approve !== 'hidden' && (
            <button
              onClick={handleApprove}
              disabled={view.approve === 'disabled'}
              className="rounded-md bg-blue-600 px-4 py-1.5 text-sm font-medium text-white transition-colors hover:bg-blue-500 disabled:opacity-50"
            >
              Approve
            </button>
          )}
        </div>
      ) : null}
      <p className={`max-w-xs text-right text-sm font-medium ${TONE[view.tone] || ''}`}>{view.headline}</p>
      {view.detail && <p className="max-w-xs text-right text-xs text-neutral-400">{view.detail}</p>}
      {view.checkProgress && <CheckProgress checks={pr.checks} tone={view.tone} />}
      {progress && MERGE_STATUSES.has(status) && <MergeProgress progress={progress} />}
      {view.note && <p className="text-right text-xs text-emerald-400">{view.note}</p>}
      {inDetail && status === 'merged' && <MergedLine pr={pr} at={mergedAt} elsewhere={!!errorMessage} />}
      {view.rework && (
        <div className={`max-w-xs rounded-md border px-2 py-1 text-right text-xs ${REWORK_TONE[view.rework.state] || 'border-neutral-700 text-neutral-300'}`} data-rework={view.rework.state}>
          <p className="font-medium">{view.rework.headline}</p>
          <p className="mt-0.5 opacity-80">{view.rework.detail}</p>
        </div>
      )}
      {view.actions.map((a) =>
        a.id === 'clearSentBack' ? (
          <div key={a.id} className="max-w-xs text-right text-xs">
            {clearing === 'confirm' ? (
              <span className="text-neutral-300">
                Clear it?{' '}
                <button onClick={clearSentBack} className="text-sky-400 hover:underline">Yes, clear</button>
                {' · '}
                <button onClick={() => setClearing(null)} className="text-neutral-500 hover:underline">Cancel</button>
              </span>
            ) : clearing === 'working' ? (
              <span className="text-neutral-500">Clearing…</span>
            ) : (
              <button onClick={() => setClearing('confirm')} className="text-sky-400 hover:underline">{a.label}</button>
            )}
            {clearing && clearing.failed && <p className="mt-1 text-amber-400">{clearing.failed}</p>}
          </div>
        ) : a.id === 'sendBackForOptions' ? (
          <div key={a.id} className="max-w-xs text-right text-xs">
            {optionsAsk === 'working' ? (
              <span className="text-neutral-500">Sending…</span>
            ) : optionsAsk === 'done' ? (
              <span className="text-emerald-400">Sent back: the author will restate the questions with options.</span>
            ) : (
              <button onClick={sendBackForOptions} className="rounded-md border border-sky-700 px-3 py-1 text-sm text-sky-300 hover:bg-sky-950">{a.label}</button>
            )}
            {optionsAsk && optionsAsk.failed && <p className="mt-1 text-amber-400">{optionsAsk.failed}</p>}
          </div>
        ) : a.id === 'answerLabelledOptions' ? (
          <div key={a.id} className="max-w-xs text-right text-xs">
            {labelledAnswer === 'working' ? (
              <span className="text-neutral-500">Submitting…</span>
            ) : labelledAnswer === 'done' ? (
              <span className="text-emerald-400">Submitted: waiting for Approve.</span>
            ) : labelledAnswer === 'picking' ? (
              <div className="flex flex-wrap justify-end gap-1">
                {pr.labelledOptions?.map((opt) => (
                  <button key={opt.letter} onClick={() => answerLabelledOption(opt.letter)} className="rounded-md border border-emerald-700 px-2 py-0.5 text-xs text-emerald-300 hover:bg-emerald-950">
                    {opt.letter}
                  </button>
                ))}
                <button onClick={() => setLabelledAnswer(null)} className="text-neutral-500 hover:underline">Cancel</button>
              </div>
            ) : (
              <button onClick={() => setLabelledAnswer('picking')} className="rounded-md border border-emerald-700 px-3 py-1 text-sm text-emerald-300 hover:bg-emerald-950">{a.label}</button>
            )}
            {labelledAnswer && labelledAnswer.failed && <p className="mt-1 text-amber-400">{labelledAnswer.failed}</p>}
          </div>
        ) : null
      )}
      {showDenyModal && (
        <DenyModal
          pr={pr}
          onClose={() => setShowDenyModal(false)}
          onDenied={(number) => {
            setShowDenyModal(false)
            onDenied(number)
          }}
        />
      )}
    </div>
  )
}

const PARITY_STYLE = {
  ok: 'bg-emerald-950 text-emerald-300',
  'sent-back': 'bg-amber-950 text-amber-300',
  'no-ticket': 'bg-red-950 text-red-300',
  elsewhere: 'bg-red-950 text-red-300'
}
const COLUMN_NAME = { backlog: 'Backlog', ready: 'Ready', blocked: 'Blocked', progress: 'In progress', review: 'In review', done: 'Done' }

// The PR's ticket and where it sits on the project's board: the one-to-one between this list and the boards.
export function TicketLine({ row, onOpenTicket }) {
  if (!row) return null
  const t = row.ticket
  return (
    <p className="mt-1 flex flex-wrap items-center gap-2 text-xs">
      {t ? (
        <button
          onClick={(e) => {
            e.stopPropagation()
            onOpenTicket?.(t.repo, t.number)
          }}
          className="truncate text-left text-neutral-400 hover:text-white"
          title="Open this ticket on its board"
        >
          {t.relation === 'part of' ? 'part of' : 'closes'} <span className="font-mono text-neutral-500">#{t.number}</span> {t.title} →
        </button>
      ) : (
        <span className="text-neutral-500">names no ticket</span>
      )}
      <span className={`rounded px-1.5 py-0.5 text-[10px] ${PARITY_STYLE[row.status]}`}>
        {row.status === 'ok' && 'board: In review ✓'}
        {row.status === 'sent-back' && 'sent back: waiting for rework'}
        {row.status === 'no-ticket' && 'no card on any board'}
        {row.status === 'elsewhere' && `board: ${COLUMN_NAME[t.column]} ✗`}
      </span>
    </p>
  )
}

export function ParitySummary(props) {
  const parity = props.parity
  if (!parity) return null
  const n = parity.prs.length
  const divClasses = `rounded border px-3 py-2 text-xs ${parity.ok ? 'border-emerald-900 bg-emerald-950/40 text-emerald-300' : 'border-red-900 bg-red-950/40 text-red-300'}`
  if (parity.ok) {
    return (
      <div className={divClasses}>
        <>Matches the boards: each of the {n} open PR{n === 1 ? '' : 's'} is paired with its ticket, and every ticket under “In review” has a PR here.</>
      </div>
    )
  }
  const pClasses = 'font-medium'
  const ulClasses = 'mt-1 list-disc pl-5'
  return (
    <div className={divClasses}>
      <p className={pClasses}>The boards and this list disagree:</p>
      <ul className={ulClasses}>
        {parity.problems.map((p, i) => (
          <li key={i}>{p}</li>
        ))}
      </ul>
    </div>
  )
}

// marvin#231: the merge queue's one line for a PR, under its title: amber when it waits (and why), sky when it is queued
// (its place) or merging. Nothing when nothing is in its way and it isn't approved.
export function QueueLine({ entry, className = '' }) {
  if (!entry?.reason) return null
  const tone = entry.tone === 'sky' ? 'text-sky-400' : 'text-amber-400'
  return <p data-queue-line={entry.state} className={`text-xs ${tone} ${className}`}>{entry.reason}</p>
}

// marvin#231 follow-up, one card for both states: while a PR waits its line says where it is in the queue; once its
// merge runs (here, or on another Mac and relayed), the stage strip says it all, so the queue line steps aside.
export function PrQueueLine({ pr, className = '' }) {
  const [merging, setMerging] = useState(false)
  useEffect(() => {
    let cancelled = false
    let pushed = false
    const off = window.api?.mr?.onMergeEvent?.((url, op) => {
      if (cancelled || url !== pr.url) return
      pushed = true
      setMerging(op?.state === 'merging')
    })
    window.api?.mr?.mergeState?.(pr.url, pr.headRefOid)
      .then((m) => { if (!cancelled && !pushed) setMerging(m?.state === 'merging') })
      .catch(() => {})
    return () => { cancelled = true; off?.() }
  }, [pr.url, pr.headRefOid])
  return merging ? null : <QueueLine entry={queueLineFor(pr)} className={className} />
}

function PrCard({ pr, parity, onOpenTicket, onApproved, onDenied, onSelect, waiting = false, helper = null }) {
  const [prEvents, setPrEvents] = useState([])

  useEffect(() => {
    if (pr.ticketNumber) {
      window.api.activity.timeline(pr.ticketNumber, pr.repo).then(setPrEvents).catch(() => {})
    }
  }, [pr.ticketNumber, pr.repo])

  // While GitHub confirms a merge, the card's border is the brand blue (round 2 on #761).
  return (
    <div
      onClick={() => onSelect(pr)}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') onSelect(pr)
      }}
      data-waiting={waiting ? '1' : undefined}
      className={`cursor-pointer rounded-lg border bg-neutral-900 p-4 transition-colors hover:bg-neutral-800/50 ${waiting ? '' : 'border-neutral-800 hover:border-neutral-700'}`}
      style={waiting ? { borderColor: BLUE.core } : undefined}
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-80">
          <p className="font-mono text-sm font-semibold text-white">
            #{pr.number} — {displayTitle(pr.title, parity?.ticket?.title)}{' '}
            {pr.repo !== 'G-Eskayo/marvin' && <span className="rounded bg-sky-950 px-1.5 py-0.5 font-sans text-[10px] font-normal text-sky-300">{pr.projectName || pr.repo.split('/')[1]}</span>}
            {pr.isDraft && <span className="ml-1 rounded bg-neutral-800 px-1.5 py-0.5 font-sans text-[10px] font-normal text-neutral-400">draft</span>}
          </p>
          <HelperChip helper={helper} />
          <PrQueueLine pr={pr} />
          {pr.hasSchema ? (
            <>
              {pr.evidence?.subsystem && (
                <p className="text-xs text-neutral-500">
                  {pr.evidence.subsystem} <VerdictBadge verdict={pr.evidence.verdict} />
                </p>
              )}
              {pr.evidence?.device && (
                <p className="mt-1 text-xs text-neutral-500">
                  Device: <span className="font-mono text-neutral-300">{pr.evidence.device}</span>
                </p>
              )}
            </>
          ) : (
            <p className="text-xs text-amber-400">No structured evidence — needs a manual look</p>
          )}
          <TicketLine row={parity} onOpenTicket={onOpenTicket} />
          {prEvents.length > 0 && <StageStrip events={prEvents} />}
        </div>
        {/* Approve/Deny live inside the same clickable card -- stop the
            click from also bubbling up to onSelect and opening the detail
            view underneath whatever action was just taken. Works
            identically for a non-schema PR -- the webhook only ever
            needed the PR url, never the parsed evidence. */}
        <div onClick={(e) => e.stopPropagation()}>
          <ApproveDenyActions pr={pr} onApproved={onApproved} onDenied={onDenied} />
        </div>
      </div>
      {pr.hasSchema && Array.isArray(pr.evidence?.metrics) ? (
        <EvidenceTable metrics={pr.evidence.metrics} />
      ) : (
        <p className="whitespace-pre-wrap font-mono text-xs text-neutral-500">
          {(pr.rawBody || '').slice(0, 400)}
          {(pr.rawBody || '').length > 400 ? '…' : ''}
        </p>
      )}
    </div>
  )
}

// Open | Merged (marvin#419): the Merged view shows history, so a merged PR never just vanishes.
// Open | Merged | Proposals (marvin#419, #102): Proposals are big north-star ideas weighed in the same place as PRs (ADR 0068).
export function ViewToggle({ view, setView, openCount, proposalCount }) {
  return (
    <div className="flex gap-1 px-6 pt-6" role="group" aria-label="Which PRs">
      {[['open', `Open${openCount != null ? ` (${openCount})` : ''}`], ['merged', 'Merged'], ['proposals', toggleLabel(proposalCount)]].map(([id, label]) => (
        <button key={id} aria-pressed={view === id} onClick={() => setView(id)}
          className={`rounded-md px-3 py-1.5 text-sm ${view === id ? 'bg-neutral-800 text-white' : 'text-neutral-400 hover:text-neutral-200'}`}>{label}</button>
      ))}
    </div>
  )
}

export default function MrReview(props) {
  const [view, setView] = useState('open')
  const [historyPr, setHistoryPr] = useState(null)
  const [historyError, setHistoryError] = useState(null)
  const [openCount, setOpenCount] = useState(null)
  const [proposalCount, setProposalCount] = useState(null)
  useEffect(() => {
    let live = true
    window.api.proposals?.list?.().then((r) => { if (live && r?.ok) setProposalCount(r.proposals.length) }).catch(() => {})
    return () => { live = false }
  }, [])
  // The Workshop's control (#862) links its unbuilt views here: Shipped opens Merged, Proposals opens Proposals.
  useEffect(() => {
    if (['open', 'merged', 'proposals'].includes(props.nav?.view)) { setHistoryPr(null); setView(props.nav.view) }
  }, [props.nav?.at])
  // Open, Merged and Proposals each keep their place; a merged PR opens at its top and Back returns to it (#755).
  useScrollPlace('mr-view', historyPr ? `merged:${historyPr.url}` : view)
  if (historyPr) {
    return <MrDetail pr={historyPr} onBack={() => setHistoryPr(null)} onOpenDocs={props.onOpenDocs} onOpenBoard={props.onOpenBoard} onOpenTicket={props.onOpenTicket} />
  }
  const openRow = (row) => {
    setHistoryError(null)
    window.api.mr.historyDetail(row.url).then((pr) => setHistoryPr(row.kind === 'refused' ? { ...pr, refusal: row } : pr)).catch((e) => setHistoryError(`Couldn’t open #${row.number} ${row.title}: ${String(e)}`))
  }
  return (
    <div className="flex h-full flex-col">
      <ViewToggle view={view} setView={setView} openCount={openCount} proposalCount={proposalCount} />
      {view === 'proposals' ? (
        <div className="min-h-0 flex-1"><ProposalsSection onCount={setProposalCount} /></div>
      ) : view === 'open' ? (
        <div className="min-h-0 flex-1"><OpenPrs {...props} onCount={setOpenCount} /></div>
      ) : (
        <div className="p-6">
          {historyError && <div role="alert" className="mb-3 rounded-lg border border-red-700 bg-red-950/50 px-4 py-3 text-sm text-red-200">{historyError}</div>}
          <MrHistory onOpen={openRow} />
        </div>
      )}
    </div>
  )
}

export function FetchBanner({ status, now = Date.now() }) {
  const b = status ? prFetchBanner(status, now) : null
  if (!b) return null
  return (
    <div role={b.tone === 'info' ? 'status' : 'alert'} data-tone={b.tone} className={`rounded-lg border px-4 py-3 text-sm ${b.tone === 'red' ? 'border-red-700 bg-red-950/50 text-red-200' : b.tone === 'info' ? 'border-slate-700 bg-slate-900/40 text-slate-300' : 'border-amber-700 bg-amber-950/40 text-amber-200'}`}>
      {b.text}
    </div>
  )
}

export function AutoMergeBanner({ report }) {
  if (!report?.ready || report.mode === 'on') return null
  return (
    <div className={`rounded-lg border px-4 py-3 text-sm ${report.disagreements?.length ? 'border-amber-700 bg-amber-950/40 text-amber-200' : 'border-emerald-700 bg-emerald-950/40 text-emerald-200'}`}>
      {report.line}
    </div>
  )
}

// GitHub disagreed with an action the screen had already shown (local-first actions): the view now shows GitHub's
// version, and this says what differed. Same amber box as the auto-merge banner above the list.
export function CorrectionNotice({ notice, onDismiss = null }) {
  return (
    <div data-correction="1" role="status" className="rounded-lg border border-amber-700 bg-amber-950/40 px-4 py-3 text-sm text-amber-200">
      <strong>GitHub disagreed{notice.number ? ` on #${notice.number}` : ''}.</strong> {notice.message}
      {onDismiss && <button onClick={onDismiss} className="ml-2 text-amber-300 hover:underline">Dismiss</button>}
    </div>
  )
}

function OpenPrs({ nav, onOpenDocs, onOpenBoard, onOpenTicket, onCount }) {
  const [fetchStatus, setFetchStatus] = useState(null)
  // marvin#1739: the last list read, drawn at once; reload() replaces it in place when the live read answers.
  const [prs, setPrs] = useState(() => savedOpenPrs(window.localStorage))
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)
  const [parity, setParity] = useState(null)
  // Auto-merge's shadow report (ADR 0064, #341): a banner once it's ready, until Gil switches it on.
  const [amReport, setAmReport] = useState(null)
  // By project (marvin#848, the owner's answers on #767): opens on By project every time; "All" is the same cards in
  // the new order. Switching is not a history step. Collapse choices are remembered across restarts.
  const [grouping, setGrouping] = useState('project')
  const [projects, setProjects] = useState(null)
  const [helperTabs, setHelperTabs] = useState([])
  const [collapsedSaved, setCollapsedSaved] = useState(() => readSaved(window.localStorage, COLLAPSED_KEY)?.value || {})

  // GitHub disagreed with an action already shown (local-first): the view now has GitHub's version; say so plainly.
  const [notice, setNotice] = useState(null)
  useEffect(() => window.api.mr.onCorrected?.((c) => setNotice({ ...c, at: Date.now() })), [])

  function reload() {
    window.api.mr.projects?.().then(setProjects).catch(() => setProjects(null))
    window.api.mr.helperTabs?.().then((t) => setHelperTabs(Array.isArray(t) ? t : [])).catch(() => setHelperTabs([]))
    window.api.mr.parity().then(setParity).catch(() => setParity(null))
    window.api.mr.autoMergeReport?.().then(setAmReport).catch(() => setAmReport(null))
    window.api.mr
      .list()
      .then(async (read) => {
        let st = null
        try { st = (await window.api.mr.listStatus?.()) || null } catch { st = null }
        // marvin#1466: a repo GitHub turned away keeps its saved last good PRs (read-only), never an empty list.
        const list = withLastGood(read, st, window.localStorage)
        setPrs(list)
        setFetchStatus(st)
        // An open detail view follows the list (a correction, finished checks); a PR gone from it keeps its last view.
        setSelected((cur) => (cur ? list.find((p) => p.key === cur.key) || cur : cur))
        // #422: an unread list is "?", never a reassuring 0.
        onCount?.(st?.errors?.length && list.length === 0 ? '?' : list.length)
        // Opening this list is what "seen" means for the tab's status dot
        // (App.jsx) -- mark every currently-listed PR, not just ones you
        // click into, since the dot is about "have you looked at the
        // list," not "have you opened every item on it."
        window.api.mr.markSeen(list.map((pr) => pr.key)).catch(() => {})
      })
      .catch((err) => setError(String(err)))
  }

  // Previously fetch-once-on-mount only -- a new MR raised while this tab
  // was already open never appeared until you switched away and back
  // (which remounts the component). Now refreshes on window.api.mr.onRefresh
  // (pushed the moment a PR is raised, see refresh_server.js), with a long
  // poll as a pure safety net for whatever that push misses. Harmless to
  // keep running while a detail view is open since `selected` doesn't
  // depend on `prs`.
  useEffect(() => {
    if (prs) onCount?.(prs.length) // the saved list's count, until the live read answers (#1739)
    reload()
    const interval = setInterval(reload, MR_LIST_REFRESH_MS)
    const unsubscribe = window.api.mr.onRefresh(reload)
    return () => {
      clearInterval(interval)
      unsubscribe()
    }
  }, [])

  // Deep link from an Activity board card: open that PR's detail once the list has it.
  const handledNav = useRef(null)
  useEffect(() => {
    if (!nav?.prKey || !prs || handledNav.current === nav.at) return
    const target = prs.find((p) => p.key === nav.prKey)
    if (target) setSelected(target)
    handledNav.current = nav.at
  }, [nav?.at, prs])

  // A denied/approved PR stops being an open PR, so its detail view no
  // longer has anything to show -- same reasoning as returning to the list
  // rather than a broken drill-down.
  function reloadAndReturnToList() {
    setSelected(null)
    reload()
  }

  // Decisions were answered on the open PR: the submit's answer already carries the PR as it now stands (local-first),
  // so it is shown at once and Approve unlocks from it; the list is then re-read from memory to match.
  function reloadKeepSelected(r) {
    if (r?.pr?.key) {
      setSelected((cur) => (cur && cur.key === r.pr.key ? r.pr : cur))
      setPrs((list) => (list ? list.map((p) => (p.key === r.pr.key ? r.pr : p)) : list))
    }
    window.api.mr
      .list()
      .then((list) => {
        setPrs(list)
        setSelected((cur) => (cur ? list.find((p) => p.key === cur.key) || cur : cur))
      })
      .catch(() => {})
  }

  // An open PR opens at its top; Back lands exactly where you clicked in the list (#755). By project and All each keep
  // their own place.
  useScrollPlace('mr-open-pr', selected ? `pr:${selected.key}` : null)
  useScrollPlace('mr-groups', selected ? null : placeValue({ grouping }))

  // The merge motion (#838): a merge GitHub confirms sweeps its card out, a new MR sweeps in where it belongs. Inside an
  // MR the list is off screen: the one you were inside plays when you go back, the rest are counted.
  const lastSelected = useRef(null)
  if (selected) lastSelected.current = selected.url
  const prsRef = useRef(prs)
  prsRef.current = prs
  const motion = useMergeMotion(prs, {
    visible: !selected,
    focus: selected ? null : lastSelected.current,
    watch: true,
    onRefused: (url, why) => {
      const pr = (prsRef.current || []).find((p) => p.url === url)
      // GitHub refused the merge: the existing notice, and the card stays in Open (it never moved).
      setNotice({ url, number: pr?.number ?? null, message: `${why || 'The merge didn’t go through.'} It stays in Open.`, at: Date.now() })
    }
  })

  if (selected) {
    return (
      <MrDetail
        pr={selected}
        notice={notice && notice.url === selected.url ? notice : null}
        onChanged={reloadKeepSelected}
        onOpenDocs={onOpenDocs}
        onOpenBoard={onOpenBoard}
        onOpenTicket={onOpenTicket}
        onBack={() => setSelected(null)}
        onApproved={reload}
        onDenied={reloadAndReturnToList}
      />
    )
  }

  if (error) {
    return <div className="flex h-full items-center justify-center text-red-400">Failed to load MRs: {error}</div>
  }
  if (prs === null) {
    return <div className="flex h-full items-center justify-center text-neutral-500">Loading…</div>
  }
  if (prs.length === 0 && motion.shown.length === 0) {
    // #422: an empty list because GitHub couldn't be reached is not "nothing to review".
    // marvin#954: nor is an empty list on the box while the Mini isn't answering.
    return fetchStatus?.errors?.length || (fetchStatus?.source?.from === 'mini' && fetchStatus.source.state !== 'fresh') ? <div className="p-6"><FetchBanner status={fetchStatus} /></div> : <EmptyState />
  }

  // Without the catalog (it failed to load) the cards aren't grouped: every PR under Other would say the wrong thing.
  const byProject = grouping === 'project' && Array.isArray(projects)
  const groups = byProject ? groupPrs(motion.shown, projects, { empty: 'show', isLive: (p) => p.status === 'active' }) : null
  const projectById = new Map((projects || []).map((p) => [p.id, p]))
  const toggle = (group) => {
    const next = toggleCollapsed(collapsedSaved, group, COLLAPSE_RULE)
    setCollapsedSaved(next)
    writeSaved(window.localStorage, COLLAPSED_KEY, next)
  }
  // Each card says its project's one name (marvin#848), not the repo's.
  const card = (pr, project) => (
    <MotionSlot key={pr.key} slotRef={motion.slotRef(pr.url)} waiting={motion.entering.has(pr.url)}>
      <PrCard
        pr={projects ? { ...pr, projectName: nameOf(pr.repo, projects) } : pr}
        parity={parity?.prs.find((r) => r.key === pr.key)}
        onOpenTicket={onOpenTicket}
        onApproved={reloadAndReturnToList}
        onDenied={reloadAndReturnToList}
        onSelect={setSelected}
        waiting={motion.isBlue(pr.url)}
        helper={helperFor(pr, helperNames(project), helperTabs)}
      />
    </MotionSlot>
  )

  return (
    <div className="flex flex-col gap-4 p-6">
      <GroupingToggle grouping={grouping} setGrouping={setGrouping} />
      <p className="text-sm text-neutral-500">
        {groups ? openLede(groups) : `${prs.length} pipeline-raised PR${prs.length === 1 ? '' : 's'} awaiting review. Click a title for the full detail view.`}
      </p>
      <AutoMergeBanner report={amReport} />
      <FetchBanner status={fetchStatus} />
      {notice && <CorrectionNotice notice={notice} onDismiss={() => setNotice(null)} />}
      <AwayNote note={motion.note} />
      <ParitySummary parity={parity} />
      <MotionChip chip={motion.chip} onDone={motion.nextChip} />
      {/* The motion holds your place itself (scrollPlan), so the browser's own scroll anchoring is off here. */}
      <div style={{ overflowAnchor: 'none' }} className={groups ? 'flex flex-col gap-3' : undefined}>
        {groups
          ? groups.map((g) => (
            <ProjectGroup key={g.id} group={g} collapsed={isCollapsed(g, collapsedSaved, COLLAPSE_RULE)} onToggle={toggle}
              renderPr={(pr) => card(pr, projectById.get(g.id))} />
          ))
          : allView(motion.shown, { sort: true }).map((pr) => card(pr, projectById.get(projectIdOfCard(pr, projects))))}
      </div>
    </div>
  )
}
