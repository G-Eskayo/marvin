import { buildRelationIndex } from './relations.js'
import { buildBoard } from './board.js'
import { rankNeedsYou } from './needs_you.js'
import { summarizeDecisions } from '../../webhook-server/decisions.js'

// { pending: [question ids], answered } for a Decisions section, else null. A body that won't parse counts as no question.
function openAsks(body) {
  try {
    const d = summarizeDecisions(body || '')
    if (!d) return null
    // answered: a well-formed section with questions and none left open (a malformed one is never answered)
    const ok = !d.problems?.length && d.questions?.length > 0
    return { pending: ok ? d.pending : [], answered: ok && d.pending.length === 0 }
  } catch {
    return null
  }
}

const RECHECK_MS = 5 * 60_000
// The relations by which an open PR names its ticket (relations.js OUT_WORD): it closes it, or is a step towards it.
const LINKED = new Set(['closes', 'part of'])

// Feeds relations.js real data (every board's tickets and PRs, every project's docs) and keeps the
// result for a minute; invalidated by the same triggers that refresh the boards and docs.
export function createRelationsService({ getRepos, getBoardData, getDocs, getProjects, getStages = () => ({}), getLive = () => new Set(), recheck = () => {}, ttlMs = 60_000, now = Date.now }) {
  let built = null // { at, index, columns }
  let lastRecheck = -Infinity

  async function build() {
    const tickets = []
    const prs = []
    const columns = new Map()
    const cards = new Map()
    const loaded = []
    const failed = [] // marvin#1466: repos whose board couldn't be read, named so a screen can keep their last good rows
    await Promise.all(
      getRepos().map(async (repo) => {
        try {
          const data = await getBoardData(repo)
          loaded.push({ repo, data })
          for (const i of data.issues) tickets.push({ ...i, repo })
          for (const p of data.prs) prs.push({ ...p, repo })
        } catch (err) {
          // one project's outage must not hide every other project's relations
          failed.push({ repo, message: String(err?.message || err).split('\n')[0] })
        }
      })
    )
    // Columns once every project's PRs are in: a PR in one repo can close, or be part of, a ticket in another
    // (marvin#1004). The same inputs the board view uses (pipeline stages, live dispatch, every project's PRs), so a
    // ticket is in the same column here as on screen -- the whole point of the parity check.
    for (const { repo, data } of loaded) {
      try {
        const board = buildBoard({ repo, issues: data.issues, prs, eventsByNumber: getStages(repo) || {}, liveNumbers: getLive(repo) })
        for (const c of board.columns) {
          for (const card of [...c.cards, ...(c.archive || [])]) {
            columns.set(`${repo}#${card.number}`, c.id)
            cards.set(`${repo}#${card.number}`, { repo, number: card.number, title: card.title, column: c.id, reason: card.reason, waitsFor: card.waitsFor || null, owner: card.owner, prs: card.prs, blockedBy: card.blockedBy || [] })
          }
        }
      } catch {
        // one project's bad data must not hide every other project's relations
      }
    }
    const docs = await getDocs().catch(() => [])
    return { at: now(), index: buildRelationIndex({ tickets, prs, docs, projects: getProjects() }), columns, cards, prs, tickets, failed }
  }

  async function ready() {
    if (!built || now() - built.at > ttlMs) built = await build()
    return built
  }

  const withColumns = (r, columns) => ({ ...r, tickets: r.tickets.map((t) => ({ ...t, column: columns.get(`${t.repo}#${t.number}`) || null })) })

  return {
    invalidate: () => {
      built = null
    },
    forTicket: async (repo, number) => {
      const b = await ready()
      return withColumns(b.index.forTicket(repo, number), b.columns)
    },
    forDoc: async (project, path) => {
      const b = await ready()
      return withColumns(b.index.forDoc(project, path), b.columns)
    },
    forPr: async (repo, number) => {
      const b = await ready()
      return withColumns(b.index.forPr(repo, number), b.columns)
    },
    // One-to-one between MR Review and the boards: every open PR paired with its ticket and that ticket's column,
    // and every ticket filed under "In review" checked against an open PR.
    parity: async () => {
      const compute = (b) => {
      // A PR is linked to a ticket by "Closes #n" or "Part of #n", in its own repo or another (marvin#1004).
      const linkedTickets = (p) => b.index.forPr(p.repo, p.number).tickets.filter((x) => LINKED.has(x.relation))
      const rows = b.prs.map((p) => {
        const links = linkedTickets(p)
        const t = links.find((x) => x.relation === 'closes') || links[0]
        const card = t && b.cards.get(`${t.repo}#${t.number}`)
        let status = 'no-ticket'
        if (card) status = card.column === 'review' ? 'ok' : card.column === 'blocked' && /sent back/i.test(card.reason) ? 'sent-back' : 'elsewhere'
        return {
          repo: p.repo, number: p.number, title: p.title, url: p.url, key: `${p.repo}#${p.number}`, status,
          ticket: card ? { repo: card.repo, number: card.number, title: card.title, column: card.column, reason: card.reason, relation: t.relation } : null
        }
      })
      // Every ticket some open PR names counts as having one, not only each PR's first ticket.
      const withPr = new Set(b.prs.filter((p) => !p.state || p.state === 'OPEN').flatMap((p) => linkedTickets(p).map((t) => `${t.repo}#${t.number}`)))
      const reviewWithoutPr = [...b.cards.values()].filter((c) => c.column === 'review' && !withPr.has(`${c.repo}#${c.number}`))
      const problems = [
        ...rows.filter((r) => r.status === 'no-ticket').map((r) => `PR #${r.number} (${r.repo.split('/')[1]}) names no ticket ("Closes #N" or "Part of #N"), so no board has a card for it`),
        ...rows.filter((r) => r.status === 'elsewhere').map((r) => `PR #${r.number} is open but its ticket #${r.ticket.number} is filed under ${r.ticket.column}`),
        ...reviewWithoutPr.map((c) => `Ticket #${c.number} (${c.repo.split('/')[1]}) is filed under In review but has no open PR`)
      ]
      return { prs: rows, reviewWithoutPr, problems, ok: problems.length === 0 }
      }
      // Two data sources with different freshness (the local stage log is instant, GitHub's PR list is cached) can
      // briefly disagree. Never alarm on one snapshot: look again with fresh data and report only what persists.
      // A real, lasting mismatch would otherwise re-read every repo on every call (~45 GitHub calls each time the MR
      // list refreshed: the dashboard's top GitHub cost, 2026-10-08). So: re-read only the repos involved, at most
      // once per RECHECK_MS; in between, the mismatch is reported as it stands.
      const first = compute(await ready())
      if (first.ok || now() - lastRecheck < RECHECK_MS) return first
      lastRecheck = now()
      const repos = [...new Set([...first.prs.filter((r) => r.status !== 'ok' && r.status !== 'sent-back').map((r) => r.repo),
        ...first.reviewWithoutPr.map((c) => c.repo)])]
      recheck(repos)
      built = null
      return compute(await ready())
    },
    // What is waiting on you, per project, from the same data the boards show.
    overview: async () => {
      const b = await ready()
      const out = {}
      for (const c of b.cards.values()) {
        const o = (out[c.repo] ||= { review: 0, needsYou: 0, blocked: 0 })
        if (c.column === 'review') o.review += 1
        if (c.column === 'blocked') o.blocked += 1
      }
      // Count needsYou from rankNeedsYou (includes both ready-for-human and needs-info)
      const needsYouRows = rankNeedsYou(b.tickets)
      for (const row of needsYouRows) {
        const o = (out[row.repo] ||= { review: 0, needsYou: 0, blocked: 0 })
        o.needsYou += 1
      }
      return out
    },
    // What linkify needs to turn "#12" and "ADR 0033" in this project's text into links.
    context: async (project) => {
      const p = getProjects().find((x) => x.id === project)
      const adrs = {}
      for (const d of await getDocs().catch(() => [])) {
        const m = d.project === project && d.path.match(/^docs\/adr\/0*(\d+)-/)
        if (m) adrs[Number(m[1])] = d.path
      }
      return { project, repo: p?.repo || null, adrs }
    },
    // Every open ticket across the registered projects, slim, with the column and reason its board gives it, and the
    // catalog ids, for the Workshop's Now view (next_step.js, #862). Same cached build as the boards: no extra GitHub call.
    openTickets: async () => {
      const b = await ready()
      const tickets = b.tickets
        .filter((t) => t.state === 'OPEN')
        .map((t) => {
          const card = b.cards.get(`${t.repo}#${t.number}`)
          return {
            repo: t.repo, number: t.number, title: t.title, url: t.url || null,
            labels: (t.labels || []).map((l) => l?.name || l).filter(Boolean),
            createdAt: t.createdAt || null, updatedAt: t.updatedAt || null,
            column: card?.column || null, reason: card?.reason || null,
            prs: (card?.prs || []).map((p) => p.number),
            // Only these carry the ticket in the Workshop; a "Part of" PR leaves it visible on its own (marvin#1203).
            closes: (card?.prs || []).filter((p) => p.relation === 'closes').map((p) => p.number),
            // Your move holds only real asks (2026-12-02): the open questions in its Decisions section and the open
            // tickets it waits on (board.js already drops closed blockers). next_step.js reads both.
            decisions: openAsks(t.body),
            blockedBy: card?.blockedBy || []
          }
        })
      return { at: b.at, tickets, projects: getProjects(), failed: b.failed || [] }
    },
    // What is waiting on you, ranked by impact: unblocks descending, priority ascending, age descending
    needsYou: async () => {
      const b = await ready()
      return rankNeedsYou(b.tickets)
    }
  }
}
