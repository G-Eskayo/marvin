// next_step (ADR 0080, rule I4): for every open ticket, PR and proposal, one next owner, one action verb and the
// section of the Workshop's Now view it belongs in. The smallest real version the Now view needs (#862); #860 grows
// this module (priority/since for the pipeline, a Python twin, `marvin next`) rather than replacing it.
//
// Pure: no React, no IPC. Every fact is one the dashboard already reads:
//   PRs        MR Review's cards (mr:list): describePrState's kind (prState.js) and the merge queue's line
//              (webhook-server/merge_order.js mergeOrder, carried as pr.mergeQueue: unbuilt answers, conflicts, place).
//   tickets    the boards' open tickets (activity:openTickets): labels and the column/reason board.js derives
//              (claimed:*, sent back, pipeline failed, stale claim, blocked, hold, ready-for-agent/-human, needs-info).
//   in motion  ticket_queue.py's running list (queue:list .running, with its machine) and each ticket's stage events
//              (activity:timeline), drawn by stage_strip.js's deriveStageStrip.
//   up next    ticket_queue.py's ready queue (queue:list .queue), already in ticket_pipeline._order_key order.
//   proposals  lib/proposals.py's open list (proposals:list).
//
//   nextStep(item, ctx) -> { owner: 'owner' | 'marvin' | 'nobody', verb, section, phase, stuckSince? }
//   buildNow(sources, now) -> { items, sections: {stuck, yours, marvin, next, waiting}, count }
//
// Sections: stuck (nobody's move, or MARVIN's step over its limit, I5) · yours · marvin (in motion) · next (the
// pipeline's ready queue) · waiting (blocked, held or not triaged: not shown in Now; see the PR's Decisions).
// Cost: O(T + P + Q) to build, then a sort per section.
import { describePrState } from './prState.js'
import { deriveStageStrip } from './stage_strip.js'
import { blocksGraph, transitiveUnblocks } from './unblocks.js'

export const SECTIONS = ['stuck', 'yours', 'marvin', 'next', 'waiting']
// I5: MARVIN's stuck steps restart after 30 min.
export const MARVIN_STUCK_MS = 30 * 60_000
// A PR problem the pipeline's scan acts on (failing checks and conflicts: ticket_pipeline._requeue_conflicted_prs)
// waits at most one scan. The scan is hourly (launchd com.marvin.ticket-pipeline, StartInterval 3600), so a problem
// is MARVIN's for one interval plus slack after its last change, then Stuck unless something real holds it.
export const SCAN_GRACE_MS = 90 * 60_000

const PRIORITY_RE = /^(?:priority:)?(p[0-3])$/
export function priorityOf(labels = []) {
  for (const l of labels) {
    const m = PRIORITY_RE.exec(String(l))
    if (m) return m[1]
  }
  return null
}
const priorityRank = (p) => (p ? Number(p[1]) : 4)

const keyOf = (repo, number) => `${repo}#${number}`
const ms = (iso) => {
  const t = Date.parse(iso)
  return Number.isFinite(t) ? t : null
}
const lastAt = (events) => (events?.length ? ms(events[events.length - 1].timestamp) : null)
// When the current run began: the latest 'claimed' event, else the first event.
function runStart(events) {
  if (!events?.length) return null
  for (let i = events.length - 1; i >= 0; i--) if (events[i].stage === 'claimed') return ms(events[i].timestamp)
  return ms(events[0].timestamp)
}

const BUILD = new Set(['claimed', 'planning', 'executing'])
const REVIEW = new Set(['verifying', 'gate', 'merging'])
// The word at the right of an in-motion row (mock-up: build · review · ship), from the stage running now.
export function phaseOf(events) {
  const s = events?.length ? events[events.length - 1].stage : null
  if (!s || BUILD.has(s)) return 'build'
  if (REVIEW.has(s)) return 'review'
  return 'ship'
}

// Your move holds only real asks (Gil, 2026-12-02): on real data 20 of 180 needs-info tickets had a question he could
// answer; 68 waited on another ticket and 84 stated no need. `decisions` is the ticket's parsed Decisions section
// ({ pending: [ids] }, relations_service openTickets via webhook-server/decisions.js), `blockedBy` board.js's OPEN
// dependencies (a closed blocker is already dropped). Anything malformed counts as no question.
const pendingAsks = (t) => (Array.isArray(t?.decisions?.pending) ? t.decisions.pending.length : 0)
const openBlockers = (t) => (Array.isArray(t?.blockedBy) ? t.blockedBy.filter((n) => Number.isInteger(n)) : [])
const waitingOn = (nums) => `Waiting on ${nums.map((n) => `#${n}`).join(', ')}`
function askOrNull(t, step) {
  const n = pendingAsks(t)
  return n ? step('owner', `Answer ${n} decision${n === 1 ? '' : 's'}`, 'yours') : null
}
function needsInfoStep(t, step) {
  const ask = askOrNull(t, step)
  if (ask) return ask
  // Answered but still needs-info: the pipeline won't take it until MARVIN acts on the answers (flips the label).
  if (t?.decisions?.answered === true) return step('marvin', 'Act on your answers', 'stuck', { stuckSince: ms(t.updatedAt) })
  const blockers = openBlockers(t)
  if (blockers.length) return step('nobody', waitingOn(blockers), 'waiting')
  return step('marvin', 'Triage: state what it needs', 'waiting')
}

// One ticket's next step. ctx: { live: Map<key, {machine}>, events: Map<key, events[]>, queued: Map<key, position>, now }
export function ticketStep(t, ctx = {}) {
  const now = ctx.now ?? Date.now()
  const labels = new Set((t.labels || []).map((l) => l.name || l))
  const key = keyOf(t.repo, t.number)
  const events = ctx.events?.get(key) || []
  const live = ctx.live?.get(key) || null
  const reason = t.reason || ''
  const step = (owner, verb, section, extra = {}) => ({ owner, verb, section, phase: null, ...extra })
  // `held` is the ticket agent's keep-it label, read as on hold by rework_status.py and incident_ladder.py too.
  const held = labels.has('hold') || labels.has('held')

  // Owner decisions nobody acted on (lib/owner_decisions.py files these once they are already overdue).
  if (labels.has('owner-decisions') && !held) return step('marvin', 'Act on your answers', 'stuck', { stuckSince: ms(t.createdAt) })
  if (held) return step('nobody', 'On hold', 'waiting')
  if (live || t.column === 'progress') {
    const moved = lastAt(events) ?? ms(t.updatedAt)
    if (moved != null && now - moved > MARVIN_STUCK_MS) return step('marvin', 'No movement', 'stuck', { stuckSince: moved })
    return step('marvin', 'Building', 'marvin', { phase: phaseOf(events) })
  }
  // In the pipeline's ready queue (ticket_queue.py): it runs next, even after a failed run (the retry is the queue's).
  const pos = ctx.queued?.get(key)
  if (pos != null) return step('marvin', pos === 1 ? 'Next' : 'Ready', 'next')
  if (t.column === 'blocked') {
    // Parked after failed builds and handed over (needs-info + the parking comment): the owner's move, not Stuck.
    // With a question for the owner it is his move; without one the failed build stays MARVIN's (below).
    if (/^Pipeline failed/.test(reason) && labels.has('needs-info')) {
      const ask = askOrNull(t, step)
      if (ask) return ask
    }
    if (/^Pipeline failed/.test(reason)) return step('marvin', 'Build failed', 'stuck', { stuckSince: lastAt(events) ?? ms(t.updatedAt) })
    if (/no activity for/.test(reason)) return step('marvin', 'No movement', 'stuck', { stuckSince: lastAt(events) ?? ms(t.updatedAt) })
    if (/^Sent back/.test(reason)) return step('marvin', 'Rework', 'next')
    if (labels.has('needs-info')) {
      const ask = askOrNull(t, step)
      if (ask) return ask
    }
    const blockers = openBlockers(t)
    return step('nobody', blockers.length ? waitingOn(blockers) : 'Blocked', 'waiting')
  }
  if (t.column === 'review') {
    // The pipeline is past the build with no PR open yet (a PR, when open, carries the ticket instead).
    const phase = phaseOf(events)
    return step('marvin', phase === 'ship' ? 'Shipping' : 'Checks running', 'marvin', { phase })
  }
  if (labels.has('needs-info')) return needsInfoStep(t, step)
  if (labels.has('ready-for-human')) return step('owner', 'Your task', 'yours')
  if (labels.has('ready-for-agent')) return step('marvin', 'Ready', 'next')
  return step('nobody', labels.has('needs-triage') ? 'Needs triage' : 'Not triaged', 'waiting')
}

// One PR's next step, from MR Review's own ranking (describePrState) and the merge queue's line. ctx as ticketStep's,
// plus tickets: Map<key, ticket> (the PR's own ticket: whether it was parked to the owner).
export function prStep(pr, ctx = {}) {
  const now = ctx.now ?? Date.now()
  const mq = pr.mergeQueue || null
  const ticketKey = pr.ticketRef != null ? keyOf(pr.repo, pr.ticketRef) : null
  const t = ticketKey ? ctx.tickets?.get(ticketKey) || null : null
  const tLabels = new Set((t?.labels || []).map((l) => l.name || l)) // names, whether labels come as strings or objects
  // Pass ticket labels to describePrState so it can correctly check approved-look (which is on the ticket, not the PR)
  const kind = describePrState(pr, { ticketLabels: t?.labels || [] }).kind
  const live = ticketKey ? ctx.live?.get(ticketKey) : null
  const events = ticketKey ? ctx.events?.get(ticketKey) || [] : []
  const step = (owner, verb, section, extra = {}) => ({ owner, verb, section, phase: null, ...extra })
  const mine = (verb, phase) => {
    if (live) {
      const moved = lastAt(events)
      if (moved != null && now - moved > MARVIN_STUCK_MS) return step('marvin', 'No movement', 'stuck', { stuckSince: moved })
    }
    return step('marvin', verb, 'marvin', { phase })
  }
  // Gil, 2026-12-06: "MARVIN is on it" must mean something is. A problem MARVIN owes a fix for is shown by what holds
  // it, in this order: a live run on its ticket (MARVIN's, Stuck once quiet), the ticket handed to the owner
  // (ready-for-human, or parked after failed builds with a question: his move), its place in the pipeline's queue
  // (Up next), the next scan (within SCAN_GRACE_MS of the last change). Nothing else -> Stuck, saying what's wrong.
  // PR 1553 sat as "Being fixed" for 3 days while its ticket had been parked to the owner.
  const owed = (problem, verb, phase, changedAt = null) => {
    if (live) return mine(verb, phase)
    if (tLabels.has('ready-for-human') || (tLabels.has('needs-info') && /^Pipeline failed/.test(t?.reason || '')))
      return step('owner', `${problem}: parked to you`, 'yours')
    const pos = ticketKey ? ctx.queued?.get(ticketKey) : null
    if (pos != null) return step('marvin', `${verb}: ${pos === 1 ? 'next' : 'in line'}`, 'next')
    const last = Math.max(...[ms(pr.createdAt), lastAt(events), changedAt].filter(Number.isFinite), -Infinity)
    if (Number.isFinite(last) && now - last <= SCAN_GRACE_MS) return mine(verb, phase)
    return step('nobody', `${problem}: nothing is fixing it`, 'stuck', { stuckSince: Number.isFinite(last) ? last : null })
  }
  // When the newest failing check finished: a re-run that failed again restarts the grace.
  const failedAt = () => {
    const runs = Array.isArray(pr.checks?.runs) ? pr.checks.runs : []
    const times = runs.filter((r) => r && r.status === 'failed').map((r) => ms(r.completedAt)).filter(Number.isFinite)
    return times.length ? Math.max(...times) : null
  }

  if (kind === 'merging') return mine('Merging', 'ship')
  if (kind === 'in-queue') return mine('In the merge queue', 'ship')
  // The merge queue's order for a PR's own blockers (merge_order.js ownReason, owner 2026-10-30): options, then
  // Decisions, then unbuilt answers, before failing checks or a conflict. They need doing whatever else is wrong.
  if (kind !== 'sent-back' && kind !== 'ticket-closed') {
    if (pr.vague || pr.decisions?.problems?.length) return step('owner', 'Send back for options', 'yours')
    const n = pr.decisions?.pending?.length || 0
    if (n) return step('owner', `Answer ${n} decision${n === 1 ? '' : 's'}`, 'yours')
    if (mq?.unbuilt) return mine('Building your answers', 'build')
  }
  if (kind === 'decision-request') return live ? mine('Building your examples', 'build') : owed('Examples queued', 'Building your examples', 'build')
  if (kind === 'sent-back') return live ? mine('Being fixed', 'build') : owed('Sent back', 'Sent back', 'build')
  if (kind === 'ticket-closed') return step('owner', 'Close it', 'yours')
  if (kind === 'conflict') {
    if (/needs a rebuild/.test(mq?.reason || '')) return step('nobody', 'Needs a rebuild', 'stuck', { stuckSince: ms(pr.createdAt) })
    return owed('Conflicts with main', 'Fixing a conflict', 'review')
  }
  if (kind === 'checks-failed') return owed('Checks failing', 'Being fixed', 'build', failedAt())
  // Nothing retakes a failed screenshot yet: past the grace this is Stuck, as MR Review already groups it.
  if (kind === 'needs-images') return owed('Screenshots missing', 'Adding images', 'review')
  if (kind === 'waiting-checks') return mine('Checks running', 'review')
  // A draft with approved mockups: waiting for approval, or building after approval.
  if (kind === 'draft-mockup') {
    return step('owner', 'Approve the look', 'yours')
  }
  if (kind === 'draft' && tLabels.has('approved-look')) {
    // Approved-look draft awaiting build: use owed logic to decide who builds
    return owed('Approved design', 'Building approved design', 'build')
  }
  // marvin#1214: a draft offers no Approve (#848), so it is never the owner's move by itself. Since #1502 a build that
  // code review held is kept as a draft labelled review-findings: MARVIN's while a run works its ticket, else it waits.
  if (kind === 'draft') {
    if (live) return mine('Fixing review findings', 'review')
    // A review-held draft is work MARVIN owes; a plain draft is a person's work in progress and just waits.
    if ((pr.labels || []).includes('review-findings')) return owed('Review findings open', 'Fixing review findings', 'review')
    return step('nobody', 'Draft', 'waiting')
  }
  if (kind === 'wrong-base') return step('owner', 'Change the base', 'yours')
  if (kind === 'error' || kind === 'tests-after-rebase') return step('owner', 'Approve again', 'yours')
  if (kind === 'ready' || kind === 'stacked') return step('owner', pr.mockups?.length ? 'Approve the look' : 'Approve', 'yours')
  return step('owner', 'Look at it', 'yours')
}

export function proposalStep() {
  return { owner: 'owner', verb: 'Weigh a proposal', section: 'yours', phase: null }
}

export function nextStep(item, ctx = {}) {
  if (item.type === 'pr') return prStep(item.pr, ctx)
  if (item.type === 'ticket') return ticketStep(item.ticket, ctx)
  if (item.type === 'proposal') return proposalStep(item.proposal, ctx)
  return { owner: 'nobody', verb: 'Unknown', section: 'waiting', phase: null }
}

// The project chip: the catalog id for the repo, else the repo's own name (a project with no catalog id).
export function projectChip(repo, projects = []) {
  const p = (projects || []).find((x) => x.repo === repo)
  return p?.id || (repo ? String(repo).split('/').pop() : null)
}

const sortBy = (fns) => (a, b) => {
  for (const f of fns) {
    const d = f(a, b)
    if (d) return d
  }
  return 0
}
const sinceAsc = (a, b) => (a.since ?? Infinity) - (b.since ?? Infinity)

// sources: { prs, tickets, projects, running, queue, proposals, events: Map<key, events[]> }. Any may be missing.
// Every open ticket is one item, unless an open PR closes it: then the PR's item carries it (`covers`).
export function buildNow(sources = {}, now = Date.now()) {
  const { prs = [], tickets = [], projects = [], running = [], queue = [], proposals = [], events = new Map() } = sources
  // The worker as the owner reads it: the registry's display name (machine_names.js), else the raw id.
  const names = sources.machines && typeof sources.machines === 'object' ? sources.machines : {}
  const workerOf = (key) => {
    const m = live.get(key)?.machine
    return m ? (typeof names[m] === 'string' && names[m]) || m : null
  }
  const live = new Map(running.map((r) => [keyOf(r.repo, r.number), r]))
  // The queue can list a ticket twice (a repo read twice); its place is its first.
  const queued = new Map()
  for (const r of queue) {
    const k = keyOf(r.repo, r.number)
    if (!queued.has(k) || r.position < queued.get(k)) queued.set(k, r.position)
  }
  const ticketByKey = new Map(tickets.map((t) => [keyOf(t.repo, t.number), t]))
  // Build one blocksGraph per repo for unblocks data
  const graphByRepo = new Map()
  const ticketsByRepo = new Map()
  for (const t of tickets) {
    if (!ticketsByRepo.has(t.repo)) ticketsByRepo.set(t.repo, [])
    ticketsByRepo.get(t.repo).push(t)
  }
  for (const [repo, repoTickets] of ticketsByRepo) {
    graphByRepo.set(repo, blocksGraph(repoTickets, repo))
  }
  const ctx = { live, events, queued, now, tickets: ticketByKey }
  const items = []
  const covered = new Set()

  for (const pr of prs) {
    const ticketKey = pr.ticketRef != null ? keyOf(pr.repo, pr.ticketRef) : null
    const ticket = ticketKey ? ticketByKey.get(ticketKey) : null
    if (ticket) covered.add(ticketKey)
    const item = { type: 'pr', key: pr.key || keyOf(pr.repo, pr.number), repo: pr.repo, number: pr.number, title: pr.title, url: pr.url, pr,
      ticketNumber: pr.ticketRef ?? null, covers: ticket ? [ticketKey] : [], priority: priorityOf(ticket?.labels), since: ms(pr.createdAt),
      worker: ticketKey ? workerOf(ticketKey) : null, events: ticketKey ? events.get(ticketKey) || [] : [] }
    items.push(item)
  }
  // Tickets a board pairs with an open PR that closes it, which MR Review's list didn't pair by its body.
  const prNumbers = new Set(prs.map((p) => keyOf(p.repo, p.number)))
  for (const t of tickets) {
    const key = keyOf(t.repo, t.number)
    if (covered.has(key)) continue
    // Only a PR that closes the ticket carries it (marvin#1203): a "Part of" PR used to swallow its parent ticket, so
    // #1198 vanished behind #1199. A saved ticket from before `closes` existed is shown on its own, never hidden.
    const closes = Array.isArray(t.closes) ? t.closes : []
    if (closes.some((n) => prNumbers.has(keyOf(t.repo, n)))) {
      const host = items.find((i) => i.type === 'pr' && i.repo === t.repo && closes.includes(i.number))
      host.covers.push(key)
      if (!host.priority) host.priority = priorityOf(t.labels)
      covered.add(key)
      continue
    }
    // A PRD parent tracks its tickets and carries no triage label by design (triage-labels.md): not a row of its own,
    // unless it asks the owner something or the pipeline has it.
    if (/^\s*PRD:/i.test(t.title || '') && !pendingAsks(t) && !live.has(key) && !queued.has(key)) continue
    items.push({ type: 'ticket', key, repo: t.repo, number: t.number, title: t.title, url: t.url, ticket: t, covers: [key],
      priority: priorityOf(t.labels), since: ms(t.createdAt), worker: workerOf(key), events: events.get(key) || [],
      position: queued.get(key) ?? null })
  }
  // A ticket running or queued that the boards didn't list (a project whose board failed to load): still shown.
  for (const r of [...running, ...queue]) {
    const key = keyOf(r.repo, r.number)
    if (covered.has(key) || items.some((i) => i.type === 'ticket' && i.key === key)) continue
    const ticket = { repo: r.repo, number: r.number, title: r.title, labels: [live.has(key) ? `claimed:${r.machine}` : 'ready-for-agent', ...(r.priority ? [r.priority] : [])], createdAt: r.createdAt || null, column: live.has(key) ? 'progress' : 'ready' }
    items.push({ type: 'ticket', key, repo: r.repo, number: r.number, title: r.title, url: null, ticket, covers: [key], priority: priorityOf(ticket.labels),
      since: ms(r.createdAt), worker: workerOf(key), events: events.get(key) || [], position: queued.get(key) ?? null })
  }
  for (const p of proposals) {
    items.push({ type: 'proposal', key: `proposal:${p.id}`, repo: null, number: null, title: p.title, proposal: p, covers: [],
      priority: null, since: ms(p.added), worker: null, events: [] })
  }

  // Build ticket maps once per repo for O(1) unblocks lookups
  const ticketMapsByRepo = new Map()
  for (const [repo, repoTickets] of ticketsByRepo.entries()) {
    ticketMapsByRepo.set(repo, new Map(repoTickets.map((t) => [t.number, t])))
  }

  for (const item of items) {
    item.step = nextStep(item, ctx)
    item.project = item.repo ? projectChip(item.repo, projects) : null
    item.startedAt = item.step.section === 'marvin' ? runStart(item.events) : null
    // Attach unblocks data to yours-section tickets only
    if (item.step.section === 'yours' && item.type === 'ticket' && item.repo && item.number) {
      const graph = graphByRepo.get(item.repo)
      const ticketMap = ticketMapsByRepo.get(item.repo)
      if (graph && ticketMap) {
        item.unblocks = transitiveUnblocks(item.number, item.repo, graph, ticketMap)
      }
    }
  }

  const sections = Object.fromEntries(SECTIONS.map((s) => [s, items.filter((i) => i.step.section === s)]))
  sections.stuck.sort(sortBy([(a, b) => (a.step.stuckSince ?? Infinity) - (b.step.stuckSince ?? Infinity)]))
  sections.yours.sort(sortBy([(a, b) => priorityRank(a.priority) - priorityRank(b.priority), sinceAsc]))
  sections.marvin.sort(sortBy([(a, b) => (a.startedAt ?? Infinity) - (b.startedAt ?? Infinity), sinceAsc]))
  sections.next.sort(sortBy([(a, b) => (a.position ?? Infinity) - (b.position ?? Infinity), (a, b) => priorityRank(a.priority) - priorityRank(b.priority), sinceAsc]))
  return { items, sections, count: sections.yours.length }
}

// The stage strip under an in-motion row: the existing derivation (stage_strip.js), drawn as thin bars.
export function stripFor(item, now = Date.now()) {
  if (!item.events?.length) return []
  return deriveStageStrip(item.events, { now, liveOverlay: { isLiveNow: !!item.worker } }).map((s) => s.status)
}

// "6 h", "40 min", "3 d": the wait or run length the mock-up shows.
export function durationText(fromMs, now = Date.now()) {
  if (fromMs == null) return null
  const m = Math.max(0, Math.floor((now - fromMs) / 60_000))
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  if (h < 48) return `${h} h`
  return `${Math.floor(h / 24)} d`
}
