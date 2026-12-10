import { ciState } from './ci_status.js'
import { summarizeDecisions, vagueness, answersAsBuilt } from './decisions.js'
import { prTicketRefs } from '../electron/main/ticket_refs.js'

// The merge queue's order (marvin#231, decided with the owner 2026-10-30): for every open PR of one repo, whether it is
// queued and where, or what it waits for, as one plain line. Pure: the webhook's runner and MR Review (both Macs) call
// it with the same facts and get the same answer, and next_step() (#860) can read the reasons later.
//
//   mergeOrder(openPrs, mainState, queue) -> { entries: {url: entry}, order: [url], next: url|null, dropped: [url] }
//
// openPrs:   one repo's open PRs, enriched by enrichForOrder() (sentBack, decisionsUnbuilt, conflict, ...).
// mainState: mainStateFrom(): is the base branch red, and which open tickets fix it.
// queue:     { items: [{url, approvedAt, conflictHead?}], failed: {url: {reason}}, lastMerged: N|null, running: url|null }
//            conflictHead: the commit the gate found conflicting; held as a conflict until a new commit replaces it.
// entry:     { url, number, queued, state, tone, reason, position, waitsFor }
//   state: running | queued (its turn will come) | waiting (blocked, or waits for something) | ready (not approved,
//   nothing in the way: no line). tone: sky for queued/running, amber for waiting, null for ready.
//
// Rules: a stacked PR waits for the PR it is built on (base first: topological, then the order approved); while main is
// red only a PR that fixes it may go; a PR's own blockers (Decisions, unbuilt answers, failing checks, a conflict) are
// said before what it waits for, since they need doing whatever merges first. Cost: O(P + Q log Q) for P open PRs and
// Q queued ones.

const CLOSES_RE = /\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+(?:([\w.-]+\/[\w.-]+))?#(\d+)/gi

const labelNames = (item) => (item?.labels || []).map((l) => (typeof l === 'string' ? l : l?.name)).filter(Boolean)

// Every ticket of this repo the PR says it closes ("Closes #N", "Fixes owner/repo#N"), in the order written.
export function closesRefs(body, repo = null) {
  const out = []
  for (const m of String(body || '').matchAll(CLOSES_RE)) {
    if (m[1] && repo && m[1].toLowerCase() !== String(repo).toLowerCase()) continue
    const n = Number(m[2])
    if (!out.includes(n)) out.push(n)
  }
  return out
}

// A ticket saying main is red: CI's own (label main-red, lib/main_red.py), or a person's hand-filed ticket — also marked by the main-red label, never by wording.
export function isRedTicket(issue) {
  const l = new Set(labelNames(issue))
  return l.has('main-red')
}
// A PR closing one of these may go while main is red: a main-red ticket, or an incident.
export function isFixTicket(issue) {
  return isRedTicket(issue) || labelNames(issue).includes('incident')
}

// What MARVIN already knows about main: CI's open main-red ticket (lib/main_red.py) and, for marvin itself, the full
// suite on a clean main (lib/main_health.py, ~/.claude/logs/main-health.json, `health`).
// A local health check (main-health.json) counts only for the commit main is on now. On 2026-11-02 the queue held
// every merge because the Mini's check from 10-31, on an older commit, still said red, while GitHub's CI on main was
// green. GitHub's CI owns main's state (its main-red job files the ticket); an old or unmatched local check is ignored.
export function healthCountsFor(health, headSha) {
  if (!health || !health.sha || !headSha) return false
  const a = String(health.sha).toLowerCase(), b = String(headSha).toLowerCase()
  return a.length >= 7 && (b.startsWith(a) || a.startsWith(b))
}

// marvin#1094 Decision A: how long GitHub CI may be silent on main's head (no checks posted, or stuck pending) before
// the queue stops waiting. Past it, a local health failure on that same commit stands in as red; with no local
// failure the queue goes on (the merge gate still tests every PR's rebased commit itself).
export const MAIN_CI_SILENT_MS = 90 * 60 * 1000

// mainCi: GitHub CI's verdict on main's head (ciState: passing / failing / pending / none), 'unreachable' when GitHub
// could not be read, or null when not read (not the engine repo). GitHub CI is the one judge of main: the local health
// check (healthRed) is display-only, except as the stand-in once CI has been silent past the deadline.
// ciSince: when the silent-CI clock started for this head (its commit date). now: for tests.
// rerunning: true when a main-red ticket is open and CI is pending/in_progress (indicates failed tests are being re-run).
export function mainStateFrom({ issues = [], health = null, base = 'main', headSha = null, mainCi = null, ciSince = null, rerunning = false, now = Date.now() } = {}) {
  const open = (issues || []).filter((i) => i && (!i.state || String(i.state).toUpperCase() === 'OPEN'))
  const byNumber = (a, b) => a - b
  const redTickets = open.filter(isRedTicket).map((i) => i.number).sort(byNumber)
  const fixTickets = open.filter(isFixTicket).map((i) => i.number).sort(byNumber)
  const healthRed = healthCountsFor(health, headSha) && health.ok === false
  const ci = mainCi == null ? null : String(mainCi)
  const silentState = ci === 'pending' || ci === 'none'
  const since = ciSince == null ? NaN : (typeof ciSince === 'number' ? ciSince : Date.parse(ciSince))
  const ciDeadlineAt = silentState && Number.isFinite(since) ? since + MAIN_CI_SILENT_MS : null
  const ciSilent = ciDeadlineAt != null && now >= ciDeadlineAt

  // Detect rerunning: only if CI is pending (not silent or timed out) and a red ticket exists on THIS commit.
  // Extract commit SHA from ticket title: "Main is red at abc1234: fix forward"
  let ticketCommitMatch = null
  if (redTickets.length > 0 && headSha && ci === 'pending') {
    for (const issue of open.filter(isRedTicket)) {
      const match = /Main is red at ([a-f0-9]{6,})/.exec(issue.title || '')
      if (match && headSha.toLowerCase().startsWith(match[1].toLowerCase())) {
        ticketCommitMatch = match[1]
        break
      }
    }
  }
  const isRerunning = rerunning || (ticketCommitMatch != null)
  const pending = ci === 'unreachable' || (silentState && !ciSilent)
  const red = !isRerunning && (redTickets.length > 0 || ci === 'failing' || (ciSilent && healthRed))
  return { base, red, pending, redTickets, fixTickets, healthRed, mainCi: ci, ciSilent, ciDeadlineAt: ciSilent ? null : ciDeadlineAt, headSha: headSha || null, rerunning: isRerunning }
}

// The facts mergeOrder reads off each PR, from what each side already has. One implementation for both.
//   issues: the repo's open tickets (labels) · unbuilt: Set of PR urls with answered-but-unbuilt Decisions
//   repairFailed: {"repo#n": headSha} whose conflict repair failed (lib/conflict_repair.py)
//   rebaseStatus: the post-merge conflict check by url (#225) · sentBack: Set of "repo#ticket" (optional)
// gateCovers (marvin#1099): names of the checks the merge gate runs itself; GitHub's copy of those doesn't hold a PR.
export function enrichForOrder(prs, { repo = null, issues = [], unbuilt = new Set(), repairFailed = {}, rebaseStatus = {}, sentBack = null, gateCovers = null } = {}) {
  const covers = Array.isArray(gateCovers) ? gateCovers.filter((n) => typeof n === 'string') : []
  const sentBackTickets = sentBack || new Set((issues || []).filter((i) => labelNames(i).includes('needs-reengagement')).map((i) => `${repo}#${i.number}`))
  return (prs || []).map((p) => {
    const r = p.repo || repo
    const ticket = closesRefs(p.body, r)[0] ?? null
    const rb = rebaseStatus?.[p.url]
    const rbConflict = rb?.state === 'conflict'
    const conflict = p.mergeable === 'CONFLICTING' || (rbConflict && (!p.mergeable || p.mergeable === 'UNKNOWN'))
    return {
      ...p,
      repo: r,
      sentBack: p.sentBack ?? (ticket !== null && sentBackTickets.has(`${r}#${ticket}`)),
      // Answers that only pick what is built need no more work (answersAsBuilt), whatever the merge server last read.
      decisionsUnbuilt: unbuilt.has(p.url) && !answersAsBuilt(p.body || ''),
      conflict,
      conflictAfter: rbConflict && Number.isFinite(rb.after) ? rb.after : null,
      repairFailed: !!p.headRefOid && repairFailed?.[`${r}#${p.number}`] === p.headRefOid,
      gateCovers: covers
    }
  })
}

export function ordinal(n) {
  const t = n % 100
  if (t >= 11 && t <= 13) return `${n}th`
  return `${n}${({ 1: 'st', 2: 'nd', 3: 'rd' })[n % 10] || 'th'}`
}

const short = (s, max = 80) => {
  const one = String(s || '').replace(/\s+/g, ' ').trim()
  return one.length > max ? `${one.slice(0, max - 1)}…` : one
}

// marvin#1097: a temporary "not yet" holds a queued PR instead of dropping it. Each code says what has to change before
// trying again is worth it; the key records that thing when the hold starts, and the hold lasts while it is unchanged.
//   checks: its checks (a check finishing changes the digest) · head: its head commit · main: main's commit
//   later: nothing to watch (the machine, a blip): tried again on a later trigger, after a back-off
export const HOLD_UNTIL = {
  CI_PENDING: 'checks', MAIN_RED: 'main', MAIN_CI_PENDING: 'main-ci', MAIN_CI_UNREACHABLE: 'main-ci', NO_UI_EVIDENCE: 'head', IMAGES_STALE: 'head', IMAGES_UNPINNED: 'head',
  GATE_INFRA: 'later', UI_EVIDENCE_UNCHECKED: 'later', DECISIONS_UNCHECKED: 'later', OWNER_DECISIONS_UNCHECKED: 'later', OWNER_DECISIONS_UNBUILT: 'later',
  // marvin#1184: GitHub or the network failing for a while (failure.js's retryable codes): try again later, bounded
  RATE_LIMITED: 'later', GITHUB_OUTAGE: 'later', TRANSIENT_NETWORK: 'later', BASE_MOVED: 'later',
  MEMORY_PRESSURE: 'memory'
}
const HOLD_TEXT = { checks: 'waits for its checks to change', head: 'waits for a new commit', main: 'waits for main to change',
  'main-ci': "waits for main's CI", memory: 'waits for memory to free up', later: 'tries again shortly' }

export function ciDigest(rollup) {
  return JSON.stringify((rollup || []).filter(Boolean).map((c) => [c.name || c.context || '', c.status || c.state || '', c.conclusion || '']).sort())
}

export function holdKey(until, pr, main) {
  if (until === 'head') return pr?.headRefOid || null
  if (until === 'checks') return `${pr?.headRefOid || ''}|${ciDigest(pr?.statusCheckRollup)}`
  if (until === 'main') return main?.headSha || null
  if (until === 'main-ci') return `${main?.headSha || ''}|${main?.mainCi || ''}` || null
  return null
}

// Still held? A key-based hold lasts while its key is unchanged (an unknown key never holds); a later-hold lasts until
// its back-off ends; a memory-hold is re-approved by memory_guard when pressure is normal.
export function stillHeld(hold, pr, main, now = Date.now()) {
  if (!hold || typeof hold !== 'object' || !HOLD_TEXT[hold.until]) return false
  if (hold.until === 'memory') return true  // memory hold: cleared only via fresh approve() (#845/#940)
  // no key to watch ("later", or main's commit unknown): the back-off alone, so a hold can never spin
  if (hold.until === 'later' || hold.key == null) return Number(hold.notBefore) > now
  return holdKey(hold.until, pr, main) === hold.key
}

export function holdReason(hold) {
  return `${short(hold.reason || hold.code, 70)} · ${HOLD_TEXT[hold.until]}`
}

// What the PR itself needs before it can merge, whatever else merges first, or null.
function ownReason(pr, base) {
  const dec = summarizeDecisions(pr.body || '')
  if (vagueness(pr.body || '') || dec?.problems?.length) return { reason: 'asks you to choose without options' }
  if (dec?.pending?.length) {
    const n = dec.pending.length
    return { reason: `${n} Decision${n === 1 ? ' is' : 's are'} waiting for you` }
  }
  if (pr.decisionsUnbuilt) return { reason: "your answers aren't built yet", unbuilt: true }
  const ci = ciState(pr.statusCheckRollup, { ignore: pr.gateCovers })
  if (ci.state === 'failing') return { reason: `checks failing: ${ci.failing.join(', ')}` }
  if (pr.conflict) {
    const after = pr.conflictAfter ? ` after #${pr.conflictAfter}` : ''
    return { reason: `conflicts with ${base}${after} · ${pr.repairFailed ? 'needs a rebuild' : 'MARVIN is fixing it'}`, conflict: true }
  }
  if (pr.sentBack) return { reason: 'sent back for rework' }
  return null
}

// The parent each stacked PR is built on (another open PR whose head branch is its base), and every PR on a loop.
function stackOf(prs, base) {
  const byHead = new Map(prs.map((p) => [p.headRefName, p]))
  const parent = new Map()
  for (const p of prs) {
    if (!p.baseRefName || p.baseRefName === base) continue
    const up = byHead.get(p.baseRefName)
    parent.set(p.url, up && up.url !== p.url ? up : null)
  }
  const loop = new Map() // url -> the loop's numbers, in order
  for (const p of prs) {
    const seen = []
    let cur = p
    while (cur && parent.get(cur.url) && !seen.includes(cur.url)) {
      seen.push(cur.url)
      cur = parent.get(cur.url)
    }
    if (cur && seen.includes(cur.url)) {
      const ring = seen.slice(seen.indexOf(cur.url)).map((u) => prs.find((x) => x.url === u).number)
      for (const u of seen.slice(seen.indexOf(cur.url))) if (!loop.has(u)) loop.set(u, ring)
    }
  }
  return { parent, loop }
}

export function mergeOrder(openPrs, mainState, queue) {
  const prs = (openPrs || []).filter((p) => p && typeof p.url === 'string')
  const main = mainState || mainStateFrom()
  const base = main.base || 'main'
  const items = (queue?.items || []).filter((i) => i && typeof i.url === 'string')
  const failed = queue?.failed || {}
  const running = queue?.running || null
  const open = new Set(prs.map((p) => p.url))
  const queuedAt = new Map()
  const heldOn = new Map()
  const holds = new Map()
  const now = Number.isFinite(queue?.now) ? queue.now : Date.now()
  for (const i of items) {
    if (!open.has(i.url) || queuedAt.has(i.url)) continue
    queuedAt.set(i.url, Number(i.approvedAt) || 0)
    if (i.conflictHead) heldOn.set(i.url, i.conflictHead)
    if (i.hold) holds.set(i.url, i.hold)
  }
  const dropped = [...new Set(items.map((i) => i.url))].filter((u) => !open.has(u))

  const { parent, loop } = stackOf(prs, base)
  const fixes = new Set(main.fixTickets || [])
  const isFix = (p) => closesRefs(p.body, p.repo).some((n) => fixes.has(n))
  const fixPrs = prs.filter(isFix).sort((a, b) => a.number - b.number)
  const redWaitsFor = fixPrs[0]?.number ?? (main.redTickets || [])[0] ?? null
  const redTicketSet = new Set(main.redTickets || [])
  const normalizeRepo = (r) => String(r || '').toLowerCase()
  const getPartOfRedTicket = (p) => {
    const refs = prTicketRefs(p.body, p.repo)
    const partOfRed = refs.find((r) =>
      r.relation === 'part-of' && normalizeRepo(r.repo) === normalizeRepo(p.repo) && redTicketSet.has(r.number)
    )
    return partOfRed?.number ?? null
  }
  const isPartOfRed = (p) => getPartOfRedTicket(p) !== null

  const entries = {}
  for (const p of prs) {
    const queued = queuedAt.has(p.url)
    let why = null
    let waitsFor = null
    if (loop.has(p.url)) {
      const ring = loop.get(p.url)
      why = { reason: `its base PRs form a loop: ${[...ring, ring[0]].map((n) => `#${n}`).join(' → ')}` }
    } else if (parent.has(p.url) && parent.get(p.url) === null) {
      why = { reason: `targets ${p.baseRefName}, which has no open PR · change its base to ${base}` }
    }
    if (!why) {
      const held = heldOn.has(p.url) && heldOn.get(p.url) === p.headRefOid
      const after = p.conflictAfter ?? (held || p.conflict ? queue?.lastMerged ?? null : null)
      why = ownReason(held ? { ...p, conflict: true, conflictAfter: after } : { ...p, conflictAfter: after }, base)
    }
    if (!why && holds.has(p.url) && stillHeld(holds.get(p.url), p, main, now)) why = { reason: holdReason(holds.get(p.url)), held: true }
    if (!why && parent.get(p.url)) {
      const up = parent.get(p.url)
      waitsFor = up.number
      why = failed[up.url] ? { reason: `waits for #${up.number} (it failed: ${short(failed[up.url].reason, 60)})` } : { reason: `waits for #${up.number} (it's built on it)` }
    }
    if (!why && main.pending) {
      let reason = "CI is still checking main"
      if (main.mainCi === 'unreachable') reason = "can't reach GitHub to check main"
      else if (main.rerunning) reason = "CI is re-running failed tests from the previous attempt"
      why = { reason }
    }
    if (!why && main.red && !isFix(p)) {
      waitsFor = redWaitsFor
      const partOfRedNum = getPartOfRedTicket(p)
      if (partOfRedNum !== null && fixPrs.length === 0) {
        why = { reason: `waits for a PR that closes #${partOfRedNum}, and none does yet` }
      } else {
        why = { reason: redWaitsFor ? `main is red · waits for #${redWaitsFor}` : 'main is red · waits for a fix' }
      }
    }
    entries[p.url] = { url: p.url, number: p.number, queued, state: why ? 'waiting' : queued ? 'queued' : 'ready', tone: why ? 'amber' : queued ? 'sky' : null,
      reason: why?.reason || null, position: null, waitsFor, ...(why?.unbuilt ? { unbuilt: true } : {}), ...(why?.conflict ? { conflict: true } : {}) }
  }

  // Every queued PR in merge order: base before what is built on it (topological), then fixes for a red main first,
  // then the order approved, then the PR number. A loop's members have no base-first order; they keep approval order.
  const rank = (p) => [main.red && isFix(p) ? 0 : 1, queuedAt.get(p.url), p.number]
  const cmp = (a, b) => { const x = rank(a), y = rank(b); return x[0] - y[0] || x[1] - y[1] || x[2] - y[2] }
  const queuedPrs = prs.filter((p) => queuedAt.has(p.url))
  const inQueue = new Set(queuedPrs.map((p) => p.url))
  const order = []
  const placed = new Set()
  const pending = [...queuedPrs].sort(cmp)
  while (pending.length) {
    const i = pending.findIndex((p) => { const up = parent.get(p.url); return loop.has(p.url) || !up || !inQueue.has(up.url) || placed.has(up.url) })
    const [p] = pending.splice(i < 0 ? 0 : i, 1)
    order.push(p.url)
    placed.add(p.url)
  }

  // Positions count what will actually run, in turn: the merge running now first, then each queued PR with nothing in
  // its way.
  const runnable = order.filter((u) => entries[u].state === 'queued' && u !== running)
  const line = running && open.has(running) ? [running, ...runnable] : runnable
  line.forEach((u, i) => {
    const e = entries[u]
    e.position = i + 1
    if (u === running) Object.assign(e, { state: 'running', tone: 'sky', reason: 'merging now', queued: true })
    else e.reason = i === 0 ? `queued · ${ordinal(1)} · starts next` : `queued · ${ordinal(i + 1)} · starts after #${entries[line[i - 1]].number}`
  })
  const next = running && open.has(running) ? null : runnable[0] || null
  return { entries, order, next, dropped }
}
