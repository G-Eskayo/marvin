import { parseTicketRef } from '../electron/main/mr_review.js'
import { recordStage } from './ticket_stages.js'

// Auto-restack (marvin#1680, PRD #1676). A stacked PR is one whose base branch is another open PR's head branch: it
// was built on that PR's work before it merged. When the base PR gets new commits (a fix, a rebase, a force-push), the
// PRs stacked on it are rebased onto its newest head and retested, so the stack stays one clean line and the merge
// queue can take it base first.
//
// Driven by the GitHub change watch (index.js, a ping per repo), never by a timer. Stateless at heart: a stacked PR
// needs a restack when its base PR's head is not already in its history (git merge-base --is-ancestor), so a missed
// ping or a webhook restart is caught up on the next one. The one thing remembered is the base head each stack was last
// seen in step with (`seen`), so a base whose history was rewritten is restacked with `--onto <that old head>`: the
// rewritten commits are dropped, not replayed over their new versions.
//
//   - Base first: stackLayers orders the stacks from the PRs on the base branch outward, and each layer reads its base's
//     head fresh, so a three-deep stack restacks the middle PR, then the top one onto the middle's new head.
//   - One restack per repo at a time. A ping while one runs marks it to start over at the next step boundary; inside a
//     step, `stillCurrent` (checked by rebaseAndRetest just before it pushes) refuses to push a result that does not
//     contain the base branch's live head. Never a stale push.
//   - A conflict goes to conflict repair (lib/conflict_repair.py repair, with the base PR's branch as the base). One it
//     cannot fix goes on the ticket's timeline and the PR is left as it was; PRs above it are not touched (their base
//     did not move).
//   - Low disk: the pass stops where it is and waits for the next ping. Each PR is all or nothing (the gate's scratch
//     clone), so nothing is ever half done.
//   - A base closed without merging: every PR stacked on it (and above) is closed with a comment saying why, and its
//     ticket goes back to the queue (claim removed, `needs-reengagement` so it is rebuilt on the base branch).
//   - A merged base is the post-merge step's job (post_merge_rebase.js moves its stacked PRs onto main).
//
// `exec` runs gh and git; `where(repo)` gives { clone, base } (throws for a project the gate cannot work on here);
// `restackBranch(job)` is merge.js restackBranch (rebaseAndRetest, in the repo's job line); `repair(job)` is
// conflict repair. All injected, so the tests run against an in-memory GitHub.

const LIST_FIELDS = 'number,url,headRefName,baseRefName,headRefOid,isCrossRepository,body'
const MAX_PASSES = 5 // restarts for a base that keeps moving; past this, the next ping carries on
const MAX_CLOSE_DEPTH = 20

// The stacks among `prs`, as layers base first: [{ parent, children }], parent being the base PR. Cross-repository PRs
// (a fork's branch is not ours to push) and cycles are left out.
export function stackLayers(prs, base) {
  const own = (prs || []).filter((p) => p && !p.isCrossRepository)
  const heads = new Set(own.map((p) => p.headRefName))
  const done = new Set()
  const layers = []
  let frontier = own.filter((p) => !heads.has(p.baseRefName))
  while (frontier.length) {
    const next = []
    for (const p of frontier) {
      if (done.has(p.headRefName)) continue
      done.add(p.headRefName)
      const children = own.filter((c) => c.baseRefName === p.headRefName && c.headRefName !== p.headRefName)
      if (children.length) layers.push({ parent: p, children })
      next.push(...children)
    }
    frontier = next
  }
  return layers
}

const firstLine = (s) => String(s?.message || s || '').replace(/\s+/g, ' ').trim().slice(0, 300)

export function createRestacker({ exec, where, restackBranch, repair, recordStageFn = recordStage, writeStatus = () => {}, log = (m) => console.error(m), seen = new Map(), now = () => new Date() }) {
  const running = new Map() // repo -> { again, done }

  function check(repo) {
    const live = running.get(repo)
    if (live) { live.again = true; return live.done }
    const run = { again: false, done: null }
    run.done = (async () => {
      let entries = []
      try {
        let place
        try { place = await where(repo) } catch { return [] } // not a project the gate works on here
        for (let pass = 0; pass < MAX_PASSES; pass++) {
          run.again = false
          const res = await onePass(repo, place, run)
          entries = res.entries
          if (!res.restart && !run.again) break
          if (pass === MAX_PASSES - 1) log(`[restack] ${repo}: a base kept moving; ${MAX_PASSES} passes, the next change carries on`)
        }
      } catch (e) {
        entries = [{ state: 'error', reason: firstLine(e), at: now().toISOString() }]
        log(`[restack] ${repo}: ${firstLine(e)}`)
      } finally {
        running.delete(repo)
      }
      try { if (entries.length) writeStatus(repo, entries) } catch { /* fail-soft */ }
      return entries
    })()
    running.set(repo, run)
    return run.done
  }

  async function onePass(repo, { clone, base }, run) {
    const at = () => now().toISOString()
    const git = (args, cwd = clone) => exec('git', args, { cwd })
    const ancestor = async (a, b, cwd = clone) => {
      try { await git(['merge-base', '--is-ancestor', a, b], cwd); return true } catch { return false }
    }
    const shaOf = async (ref) => String((await git(['rev-parse', ref])).stdout || '').trim()
    const liveSha = async (branch) => String((await git(['ls-remote', 'origin', `refs/heads/${branch}`])).stdout || '').split(/\s/)[0]

    let prs
    try {
      const out = await exec('gh', ['pr', 'list', '--repo', repo, '--state', 'open', '--limit', '100', '--json', LIST_FIELDS])
      prs = JSON.parse(out?.stdout ?? '')
      if (!Array.isArray(prs)) throw new Error('the PR list was not a list')
    } catch (e) {
      const reason = `could not list the open PRs to restack them: ${firstLine(e)}`
      log(`[restack] ${repo}: ${reason}`)
      return { entries: [{ state: 'error', reason, at: at() }] }
    }
    const entries = []
    prs = prs.filter((p) => p && !p.isCrossRepository)

    // Bases closed without merging. A PR closed here is gone for the PRs above it too (closedHere), so a whole stack
    // closes in one pass without waiting for GitHub's list to catch up.
    const closedHere = new Map() // head branch -> PR number
    for (let depth = 0; depth < MAX_CLOSE_DEPTH; depth++) {
      const heads = new Set(prs.map((p) => p.headRefName))
      const orphans = prs.filter((p) => p.baseRefName !== base && !heads.has(p.baseRefName))
      let closedAny = false
      for (const pr of orphans) {
        let gone = closedHere.has(pr.baseRefName) ? { number: closedHere.get(pr.baseRefName) } : null
        if (!gone) {
          try {
            const out = await exec('gh', ['pr', 'list', '--repo', repo, '--head', pr.baseRefName, '--state', 'all', '--limit', '20', '--json', 'number,url,state,mergedAt'])
            const list = JSON.parse(out?.stdout ?? '[]')
            // Only a branch whose every PR was closed unmerged: a merged one is the post-merge step's, an open one is live.
            if (Array.isArray(list) && list.length && list.every((p) => p.state === 'CLOSED' && !p.mergedAt)) gone = list[0]
          } catch (e) {
            log(`[restack] ${repo}: could not look up ${pr.baseRefName} for PR #${pr.number}: ${firstLine(e)}`)
          }
        }
        if (!gone) continue
        entries.push(await closeStacked(repo, base, pr, gone, at))
        closedHere.set(pr.headRefName, pr.number)
        closedAny = true
      }
      prs = prs.filter((p) => !closedHere.has(p.headRefName))
      if (!closedAny) break
    }

    for (const { parent, children } of stackLayers(prs, base)) {
      if (run.again) return { entries, restart: true }
      const branch = parent.headRefName
      await git(['fetch', 'origin', branch, ...children.map((c) => c.headRefName)])
      const parentSha = await shaOf(`origin/${branch}`)
      const behind = []
      for (const c of children) if (!(await ancestor(parentSha, `origin/${c.headRefName}`))) behind.push(c)
      const key = `${repo}#${branch}`
      if (!behind.length) { seen.set(key, parentSha); continue }
      const lastInStep = seen.get(key)
      for (const c of behind) {
        if (run.again) return { entries, restart: true }
        const ref = parseTicketRef(c.body || '')
        const ticket = ref === null ? null : Number(ref)
        const entry = { pr: c.number, url: c.url, parent: parent.number, ticket, at: at() }
        const oldHead = await shaOf(`origin/${c.headRefName}`).catch(() => '')
        const onto = lastInStep && lastInStep !== parentSha && await ancestor(lastInStep, `origin/${c.headRefName}`) ? lastInStep : null
        // Just before the push: does the result contain the base branch's head as GitHub has it now? A head this
        // clone has not fetched, or any failure, is a no: start over rather than push something stale.
        const stillCurrent = async (dir) => {
          const sha = await liveSha(branch)
          return !!sha && ancestor(sha, 'HEAD', dir)
        }
        let res
        try {
          res = await restackBranch({ repo, head: c.headRefName, parent: branch, onto, stillCurrent })
        } catch (e) {
          res = { ok: false, reason: firstLine(e) }
        }
        res = res || { ok: false, reason: 'the restack gave no answer' }
        if (res.ok) {
          if (oldHead) seen.set(`${repo}#${c.headRefName}`, oldHead) // so PRs on top of this one restack --onto it
          entries.push({ ...entry, state: 'restacked', onto })
          continue
        }
        if (res.stale) {
          entries.push({ ...entry, state: 'stale', reason: firstLine(res.reason) })
          return { entries, restart: true }
        }
        if (res.disk) {
          entries.push({ ...entry, state: 'waiting', reason: firstLine(res.reason) })
          log(`[restack] ${repo}: waiting for disk space before restacking PR #${c.number}`)
          return { entries }
        }
        if (res.conflict) {
          let fix
          try {
            fix = await repair({ repo, head: c.headRefName, base: branch, pr: c })
          } catch (e) {
            fix = { outcome: 'error', reason: firstLine(e) }
          }
          if (fix?.outcome === 'repaired') {
            if (oldHead) seen.set(`${repo}#${c.headRefName}`, oldHead)
            entries.push({ ...entry, state: 'repaired', detail: firstLine(fix.detail || '') })
            // Repair pushes by itself: if the base moved while it worked, restack again onto the newest head.
            const live = await liveSha(branch).catch(() => '')
            if (live !== parentSha) return { entries, restart: true }
            continue
          }
          const why = firstLine(fix?.reason || res.reason)
          entries.push({ ...entry, state: 'conflict', reason: why })
          if (ticket !== null) {
            try { recordStageFn(ticket, 'gate', 'failed', `RESTACK_CONFLICT onto PR #${parent.number} (${branch}): ${why}`, { repo }) } catch { /* fail-soft */ }
          }
          continue
        }
        entries.push({ ...entry, state: 'failed', reason: firstLine(res.reason) })
      }
    }
    return { entries }
  }

  async function closeStacked(repo, base, pr, gone, at) {
    const ref = parseTicketRef(pr.body || '')
    const ticket = ref === null ? null : Number(ref)
    const entry = { pr: pr.number, url: pr.url, parent: gone.number ?? null, ticket, at: at() }
    const why = `PR #${gone.number} (\`${pr.baseRefName}\`), which this PR was stacked on, was closed without merging, so this work can no longer land as it was built.`
    const comment = `**Closed by the restack:** ${why}${ticket !== null ? ` Ticket #${ticket} goes back to the queue, to be rebuilt on ${base}.` : ''}`
    try {
      await exec('gh', ['pr', 'close', pr.url, '--comment', comment])
    } catch (e) {
      return { ...entry, state: 'error', reason: `could not close it: ${firstLine(e)}` }
    }
    if (ticket !== null) {
      try {
        const out = await exec('gh', ['issue', 'view', String(ticket), '--repo', repo, '--json', 'state,labels'])
        const issue = JSON.parse(out?.stdout ?? '{}')
        if (String(issue.state).toUpperCase() === 'OPEN') {
          const claims = (issue.labels || []).map((l) => l.name).filter((n) => n.startsWith('claimed:'))
          const args = ['issue', 'edit', String(ticket), '--repo', repo, ...claims.flatMap((n) => ['--remove-label', n]), '--add-label', 'needs-reengagement']
          try {
            await exec('gh', args)
          } catch {
            await exec('gh', ['label', 'create', 'needs-reengagement', '--repo', repo, '--color', 'd93f0b', '--description', 'Sent back: rebuild on the current base branch']).catch(() => {})
            await exec('gh', args)
          }
          await exec('gh', ['issue', 'comment', String(ticket), '--repo', repo, '--body', `Back in the queue: PR #${pr.number} was closed because ${why} It will be rebuilt on ${base}.`])
          try { recordStageFn(ticket, 'gate', 'failed', `RESTACK_BASE_CLOSED: PR #${gone.number} closed unmerged; PR #${pr.number} closed, ticket requeued`, { repo }) } catch { /* fail-soft */ }
        }
      } catch (e) {
        return { ...entry, state: 'closed', reason: `closed, but the ticket could not be requeued: ${firstLine(e)}` }
      }
    }
    return { ...entry, state: 'closed' }
  }

  return { check }
}
