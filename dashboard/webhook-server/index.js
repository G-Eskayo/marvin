import { readFileSync } from 'fs'
import os from 'os'
import path from 'path'
import { createServer } from 'http'
import { mergePr, baselineFailsOnMain, mergesAhead, execWithGroupTimeout, runDiskFirstAid, memoryGuardCheck, withMergeMark, forgetQueuedMerge, readMergeReady, sweepGateClones, repoJobsDone, repoJobsBusy, triggerTicketPipeline } from './merge.js'
import { createMergeQueue, createQueueStore } from './merge_queue.js'
import { runQueued } from './auto_merge_recheck.js'
import { createUnbuiltCache, createFixTicketsCache, createQueueLoader, createBaseLookup, createFollowUpRequester, readMainHealth, readRepairFailures } from './merge_facts.js'
import { pendingCheckHeads } from '../electron/main/mr_repos.js'
import { snapshotExec } from './pr_snapshot.js'
import { createMergeTracker, createInflightStore, takeInterruptedMerges, recordMergeDuration, estimateMergeMs, machineLoad, approveResponder, wantsStream, createMergeLatch, alreadyMergingBody } from './merge_progress.js'
import { resolveDeviceId, peerHosts, isPrimaryHost } from '../electron/main/device_identity.js'
import { sendFeedback, dropEntirely, handleDenyRequest } from './deny.js'
import { forwardRefreshPing } from './refresh_relay.js'
import { announceMergeHost, relayMergeHostUp } from './merge_host_announce.js'
import { createStageRelay, createLiveMerges, allowedPeerAddress, cleanStageMessage, stageFanOut } from './merge_stage_relay.js'
import { copyRoute } from './copy_route.js'
import { loadGhToken } from './gh_auth.js'
import { useGhGate } from '../electron/main/path.js'
import { failureResponse } from './failure.js'
import { timeRequest } from '../electron/main/timing.js'
import { recordApproveError, approveErrorLine } from './refusal_log.js'
import { appendMerge, readMergeHistory } from './merge_history.js'
import { appendError } from '../electron/main/error_log.js'
import { readRebaseStatus } from './rebase_status.js'
import { readLiveSessions } from './sessions.js'
import { listLocalChats } from '../electron/main/chat_tabs.js'
import { gateCheckNames } from './ci_status.js'
import { engineRepo } from '../electron/main/instance.js'
import { listHelpers } from './chat_helpers.js'
import { startChangeWatch, createGithubProbe, startCheckWatch, createCheckProbe } from './gh_watch.js'
import { createGithubFeedWriter } from './github_feed_writer.js'
import { gateCooldownUntil } from '../electron/main/github_state.js'
import { readRegistry } from '../electron/main/boards.js'
import { execFile } from 'child_process'
import { promisify } from 'util'
import { createPortfolio } from '../electron/main/portfolio.js'
import { handlePortfolioRequest } from '../electron/main/portfolio_remote.js'
import { resolveServiceDefaults } from '../electron/main/device_identity.js'
import { createRebuildCheckTrigger } from './rebuild_check.js'
import { createWebhookRestartCheckTrigger, restartAfterRun } from './webhook_restart_check.js'
import { supportRepos, createSupportSync } from './support_sync.js'
import { handleSafetyRequest, SAFETY_MAX_BODY } from './safety_labels.js'
import { handleGithubWebhookRequest, createDeliveryDedup, createChangeRelay, loadGithubWebhookSecret, readRawBody, GITHUB_WEBHOOK_MAX_BODY, handleRelayRequest, RELAY_SIGNATURE_HEADER } from './github_webhook.js'

// Authenticate gh/git children from the pipeline's shared credential file (see gh_auth.js).
const ghTokenSource = loadGhToken()
// ...and through the GitHub gate (path.js), so dashboard clicks share the cooldown with every other caller.
useGhGate()

const PORT = process.env.PORT || 7878
const webhookSecret = loadGithubWebhookSecret()

// ADR 0038: this is the dev host, so the Portfolio tab's backend runs here and other machines' dashboards call it.
const portfolio = createPortfolio({ exec: promisify(execFile) })
const PORTFOLIO_MAX_BODY = 1024 * 1024   // the largest argument is a project spec, which portfolio.js caps at 200 KB

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    let body = ''
    req.on('data', (chunk) => {
      body += chunk
      if (body.length > limit) {
        reject(new Error('Body too large'))
        req.destroy()
      }
    })
    req.on('end', () => resolve(body))
    req.on('error', reject)
  })
}

// Handle draft-mockup approval: apply approved-look label to ticket, post comment, trigger scan
async function handleDraftMockupApproval(prUrl, approvedBy, reply, { execFile: exec = execFile } = {}) {
  const promisified = promisify(exec)
  try {
    // Parse PR URL to get repo and PR number
    const match = prUrl.match(/github\.com\/([\w.-]+\/[\w.-]+)\/pull\/(\d+)/)
    if (!match) {
      reply.result(400, { merged: false, error: 'Could not parse PR URL' })
      return
    }
    const [, repo, prNumber] = match

    // Get PR details to find ticket number
    const prResult = await promisified('gh', ['pr', 'view', prNumber, '--repo', repo, '--json', 'body,isDraft'])
    const pr = JSON.parse(prResult.stdout)
    if (!pr.isDraft) {
      reply.result(400, { merged: false, error: 'PR is not a draft' })
      return
    }

    // Extract ticket repo and number from PR body (looks for "Closes owner/repo#123" or similar)
    const ticketMatch = pr.body.match(/(?:Closes|Part of)\s+((?:[\w.-]+\/[\w.-]+)?#(\d+))/)
    if (!ticketMatch) {
      reply.result(400, { merged: false, error: 'Could not find ticket number in PR' })
      return
    }
    const ticketRef = ticketMatch[1]  // e.g., "owner/repo#123" or "#123"
    const ticketNumber = ticketMatch[2]
    // Extract repo from ticket reference if present, otherwise use PR's repo
    const ticketRepoMatch = ticketRef.match(/^([\w.-]+\/[\w.-]+)#/)
    const ticketRepo = ticketRepoMatch ? ticketRepoMatch[1] : repo

    // Check if already approved (idempotency): read ticket labels
    const ticketCheckResult = await promisified('gh', ['issue', 'view', ticketNumber, '--repo', ticketRepo, '--json', 'labels'])
    const ticketData = JSON.parse(ticketCheckResult.stdout)
    const hasApprovedLook = (ticketData.labels || []).some((l) => l.name === 'approved-look')

    // Only label and comment if not already approved (idempotent)
    if (!hasApprovedLook) {
      // Add approved-look label to the ticket (in its repo, not necessarily the PR's repo)
      await promisified('gh', ['issue', 'edit', ticketNumber, '--repo', ticketRepo, '--add-label', 'approved-look'], { stdio: 'pipe' })

      // Post comment to PR
      const comment = 'The look is approved! Starting the build…'
      await promisified('gh', ['pr', 'comment', prNumber, '--repo', repo, '--body', comment], { stdio: 'pipe' })

      // Trigger ticket pipeline scan
      try {
        await triggerTicketPipeline()
      } catch (e) {
        // Best effort: scan will run on its own schedule
      }
    }

    reply.result(200, { buildStarted: true, ticket: ticketNumber, message: 'Approved design build started' })
  } catch (error) {
    console.error('[draft-mockup-approval] error:', error.message)
    reply.result(500, { merged: false, error: `Failed to process approved-look: ${error.message}` })
  }
}
// The Electron app's own tiny local server (electron/main/index.js),
// separate from this process -- see refresh_relay.js for why the hop
// exists at all.
const DASHBOARD_REFRESH_URL = process.env.MARVIN_DASHBOARD_REFRESH_URL || 'http://localhost:7879/refresh'

// The mobile backend's refresh listener (best-effort forward; mobile backend may not be running).
// Resolves to localhost when running on the primary host, or the primary host's Tailscale name otherwise.
const serviceDefaults = resolveServiceDefaults()
const MOBILE_REFRESH_PORT = process.env.MARVIN_MOBILE_REFRESH_PORT || '7881'
const MOBILE_REFRESH_URL = process.env.MARVIN_MOBILE_REFRESH_URL || `http://${serviceDefaults.host}:${MOBILE_REFRESH_PORT}/refresh`

function postJson(url, body) {
  return fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  })
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let body = ''
    req.on('data', (chunk) => {
      body += chunk
    })
    req.on('end', () => {
      try {
        resolve(JSON.parse(body))
      } catch {
        reject(new Error('Invalid JSON body'))
      }
    })
  })
}

const server = createServer(async (req, res) => {
  timeRequest(req, res) // every route timed into ~/.claude/logs/dashboard-timing.jsonl (#236)
  // This Mac's own stamped copies for a peer whose copy went stale (marvin#1223). Tailscale and loopback only.
  if (copyRoute(req, res)) return
  // mr_raiser.py hits this the moment a PR is raised (any machine) so an
  // already-open dashboard on THIS machine refreshes immediately instead
  // of waiting on its own fallback poll. Responds before the forward
  // resolves -- the caller (an autonomous pipeline run) shouldn't wait on
  // whether a dashboard happens to be open here.
  if (req.method === 'POST' && req.url === '/mr-ready') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: true }))
    forwardRefreshPing(DASHBOARD_REFRESH_URL, postJson)
    forwardRefreshPing(MOBILE_REFRESH_URL, postJson)
    return
  }

  // The safety monitor's shared calibration (safety_labels.js): other Macs deliver review answers, read the tau map.
  if (req.url === '/safety/label' || req.url === '/safety/taus') {
    let body = ''
    if (req.method === 'POST') {
      try {
        body = await readBody(req, SAFETY_MAX_BODY)
      } catch (err) {
        res.writeHead(413, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: err.message }))
        return
      }
    }
    const calibrateScript = path.join(os.homedir(), '.agents', 'skills', 'safety-monitor', 'scripts', 'calibrate.py')
    const python = path.join(os.homedir(), '.agents', 'venv', 'bin', 'python')
    const run = async (args) => (await promisify(execFile)(python, [calibrateScript, ...args], { timeout: 30_000 })).stdout
    const { status, json } = await handleSafetyRequest({ method: req.method, url: req.url, body }, run)
    res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(json))
    return
  }

  // GitHub webhook: real push notifications HMAC-verified and relayed to peers (ADR 0075).
  // Check required headers first to avoid buffering untrusted bodies.
  if (req.method === 'POST' && req.url === '/github-webhook') {
    const signature = req.headers?.['x-hub-signature-256']
    const deliveryId = req.headers?.['x-github-delivery']
    const eventType = req.headers?.['x-github-event']

    // Early reject if headers are missing or invalid, before reading body.
    if (!signature || !deliveryId || !eventType) {
      res.writeHead(400, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'missing required headers' }))
      return
    }

    let rawBody = null
    try {
      rawBody = await readRawBody(req, GITHUB_WEBHOOK_MAX_BODY)
    } catch (err) {
      res.writeHead(413, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'body too large' }))
      return
    }
    const { status, body } = await handleGithubWebhookRequest(req, rawBody, {
      secret: process.env.GITHUB_WEBHOOK_SECRET,
      allowedRepos: () => readRegistry().map((b) => b.repo),
      dedup: webhookDedup,
      onChange: onRepoChanged,
      relay: githubChangeRelay
    })
    res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body))
    return
  }

  // GitHub webhook relay: a peer that got the webhook passes it on. Signed with the shared secret, never trusted from
  // loopback (Funnel's public traffic arrives from 127.0.0.1): github_webhook.handleRelayRequest (#1572 review).
  if (req.method === 'POST' && req.url === '/github-webhook-relay') {
    let rawBody
    try {
      rawBody = await readRawBody(req, 64 * 1024)
    } catch {
      res.writeHead(413, { 'Content-Type': 'application/json' }).end('{"ok":false}')
      return
    }
    const { status, body } = handleRelayRequest(
      { remoteAddress: req.socket?.remoteAddress, rawBody, signature: req.headers?.[RELAY_SIGNATURE_HEADER] },
      { secret: process.env.GITHUB_WEBHOOK_SECRET, allowedRepos: () => readRegistry().map((b) => b.repo), onChange: onRepoChanged })
    res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body))
    return
  }

  if (req.method === 'POST' && req.url.startsWith('/portfolio/')) {
    let body
    try {
      body = await readBody(req, PORTFOLIO_MAX_BODY)
    } catch (err) {
      res.writeHead(413, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: err.message }))
      return
    }
    const { status, json } = await handlePortfolioRequest(portfolio, req.url, body)
    res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(json))
    return
  }

  // The latest post-merge rebase result per open PR (#225), for MR Review on any machine.
  // Auto-merge's shadow state (ADR 0064, #341): read-only, for MR Review on either Mac.
  if (req.method === 'GET' && req.url === '/auto-merge-shadow') {
    let body = '{}'
    try {
      body = readFileSync(path.join(os.homedir(), '.claude', 'logs', 'auto-merge-shadow.json'), 'utf-8')
      JSON.parse(body)
    } catch {
      body = '{}'
    }
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(body)
    return
  }

  // MR Review's Merged view (#419): what this server merged and every Approve it refused, for either Mac.
  if (req.method === 'GET' && req.url === '/merge-history') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(readMergeHistory()))
    return
  }

  // marvin#1488 follow-after-drop: a merge that lost contact may still be running; check the in-flight store.
  if (req.method === 'GET' && req.url === '/inflight') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(inflight.read()))
    return
  }

  // marvin#231: the merge queue, for MR Review on either Mac and the phone: what is queued per repo (in approval order),
  // what left it failing, what runs now, and the facts the order is worked out from that only this Mac has.
  if (req.method === 'GET' && req.url === '/merge-queue') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({
      repos: mergeQueue.snapshot(),
      facts: { unbuilt: [...unbuiltCache.get()], unbuiltAt: unbuiltCache.at(), repairFailed: readRepairFailures(), health: readMainHealth(), tickets: fixTickets.get(), gateCovers: { [engineRepo()]: gateCheckNames() } },
      machine: machineId
    }))
    return
  }

  if (req.method === 'GET' && req.url === '/rebase-status') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(readRebaseStatus()))
    return
  }

  if (req.method === 'GET' && req.url === '/sessions') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ sessions: readLiveSessions() }))
    return
  }

  // Chat tabs on this Mac (marvin#1064), for the other Mac's Sessions list. Read-only, like /sessions: names, state and
  // titles, never a way to reach a chat (sending is IPC-only, #1067).
  if (req.method === 'GET' && req.url === '/chats') {
    listLocalChats()
      .then((got) => res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(got)))
      .catch(() => res.writeHead(503, { 'Content-Type': 'application/json' }).end(JSON.stringify({ error: 'chat list unavailable' })))
    return
  }

  // Chat helpers on this Mac (#612), for the other Mac's Activity tab. Read-only, like /sessions.
  if (req.method === 'GET' && req.url === '/helpers') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ helpers: listHelpers() }))
    return
  }

  // marvin#762: another Mac's webhook just started, so it can merge again: tell the dashboard here, which retries the
  // approvals it saved while no Mac could merge. Only ever triggers that retry; the body names the machine, nothing more.
  // marvin#231 follow-up: a merge's stage event from the merge server on another Mac, for the dashboard here (topic
  // 'merge', as if it were local). Only the owner's Macs may send it (loopback or Tailscale); never relayed onward.
  if (req.method === 'POST' && req.url === '/merge-stage') {
    if (!allowedPeerAddress(req.socket?.remoteAddress)) {
      res.writeHead(403, { 'Content-Type': 'application/json' }).end('{"ok":false}')
      return
    }
    let msg = null
    try { msg = cleanStageMessage(JSON.parse(await readBody(req, 64 * 1024))) } catch { msg = null }
    if (!msg) {
      res.writeHead(400, { 'Content-Type': 'application/json' }).end('{"ok":false}')
      return
    }
    res.writeHead(200, { 'Content-Type': 'application/json' }).end('{"ok":true}')
    forwardRefreshPing(DASHBOARD_REFRESH_URL, (url) => postJson(url, { topics: ['merge'], source: 'merge-relay', merge: msg }))
    return
  }

  // ...and where a merge running here is now, read once by a dashboard that opens mid-merge (or sees the queue say a
  // PR is merging without having its strip): one url, or every merge still running.
  if (req.method === 'GET' && req.url.split('?')[0] === '/merge-progress') {
    const want = new URL(req.url, 'http://localhost').searchParams.get('url')
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(want ? { merge: liveMerges.get(want) } : { merges: liveMerges.running() }))
    return
  }

  if (req.method === 'POST' && req.url === '/merge-host-up') {
    let body = null
    try { body = await readJsonBody(req) } catch { /* the trigger is the request itself */ }
    await relayMergeHostUp(body, { localRefreshUrl: DASHBOARD_REFRESH_URL, post: postJson })
    res.writeHead(200, { 'Content-Type': 'application/json' }).end('{"ok":true}')
    return
  }

  // marvin#940 part 4: a dashboard asks whether this Mac is fit to merge in the Mini's place (awake, on power, at home,
  // idle), and tells the Mini to drop its queued copy before another Mac merges it. Read-only and one queue file.
  if (req.method === 'GET' && req.url.split('?')[0] === '/merge-ready') {
    const repo = new URL(req.url, 'http://localhost').searchParams.get('repo') || ''
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(await readMergeReady(repo)))
    return
  }
  if (req.method === 'POST' && req.url === '/merge-forget') {
    let body = null
    try { body = await readJsonBody(req) } catch { /* answered below */ }
    const prUrl = typeof body?.pr_url === 'string' && body.pr_url.startsWith('https://github.com/') ? body.pr_url : null
    res.writeHead(prUrl ? 200 : 400, { 'Content-Type': 'application/json' }).end(JSON.stringify({ forgotten: prUrl ? await forgetQueuedMerge(prUrl) : false }))
    return
  }

  if (req.method !== 'POST' || (req.url !== '/approve' && req.url !== '/deny')) {
    res.writeHead(404).end()
    return
  }

  const isApprove = req.url === '/approve'
  const invalidBodyKey = isApprove ? 'merged' : 'done'

  let payload
  try {
    payload = await readJsonBody(req)
  } catch (err) {
    res.writeHead(400, { 'Content-Type': 'application/json' }).end(
      JSON.stringify({ [invalidBodyKey]: false, error: err.message })
    )
    return
  }

  if (isApprove) {
    const prUrl = typeof payload?.pr_url === 'string' && payload.pr_url.startsWith('https://github.com/') ? payload.pr_url : null
    const reply = approveResponder(res, { streaming: !!prUrl && wantsStream(req.headers.accept) })
    // Not a PR url: refused at once, as before (mergePr's own check says why).
    if (!prUrl) {
      const { status, body } = await runMerge(payload?.pr_url, { by: payload?.by, reply })
      reply.result(status, body)
      return
    }

    // Check if this is a draft-mockup approval (draft PR with mockups, not a merge)
    try {
      const checkResult = await promisify(execFile)('gh', ['pr', 'view', prUrl, '--json', 'isDraft,body,files'])
      const prData = JSON.parse(checkResult.stdout)
      if (prData.isDraft && prData.body) {
        // Use the same mock-up detection as mr_review.js: <!-- marvin:mockup path --> markers in body, or docs/design/**/index.html files
        const MARKER = /<!--\s*marvin:mockup\s+([^\s>]+)\s*-->/gi
        const DESIGN_PAGE = /^docs\/design\/(?:.+\/)?index\.html$/
        const withoutCode = (body) => String(body || '')
          .replace(/^\s*(```|~~~)[\s\S]*?^\s*\1[^\n]*$/gm, '')
          .replace(/`[^`\n]*`/g, '')
        const marked = []
        for (const m of withoutCode(prData.body).matchAll(MARKER)) {
          marked.push(m[1])
        }
        const hasMockups = marked.length > 0 || (Array.isArray(prData.files) && prData.files.some((f) => DESIGN_PAGE.test(f.path)))
        if (hasMockups) {
          // This is a draft-mockup approval: apply approved-look label instead of merging
          await handleDraftMockupApproval(prUrl, payload?.by, reply, { execFile })
          return
        }
      }
    } catch (e) {
      // Draft check failed (timeout, network, bad JSON, auth): refuse the merge to avoid silently merging a draft
      reply.result(503, { merged: false, error: `Could not verify draft status: ${e.message}`, dependency_failure: true })
      return
    }
    // marvin#766: a PR this process is already merging is not started again (a retry after a dropped stream).
    if (mergeQueue.isRunning(prUrl)) {
      reply.result(409, alreadyMergingBody(machineId))
      return
    }
    // marvin#231: Approve queues the merge. The queue merges in the order it works out (stacked PRs base first, only the
    // fix while main is red), one at a time per repo. When this PR is next it runs now and this response follows it,
    // as before; otherwise the answer is its place and what it waits for, and it merges by itself when its turn comes.
    // marvin#940: this Approve drops the same PR's copy queued for memory, so the memory queue never runs it twice.
    if (payload.by !== 'memory-queue') await forgetQueuedMerge(prUrl)
    let answered = false
    const attach = {
      url: prUrl,
      reply,
      queued: (entry) => {
        if (answered) return
        answered = true
        reply.result(200, queuedBody(prUrl, entry))
      },
      ran: () => { answered = true }
    }
    try {
      await mergeQueue.approve(repoOfPr(prUrl), prUrl, { by: payload.by === 'auto' ? 'auto' : payload.by === 'memory-queue' ? 'memory-queue' : 'you', attach })
    } finally {
      if (!answered) attach.queued(mergeQueue.view(repoOfPr(prUrl))?.entries?.[prUrl] || null)
      // marvin#940: an approval that waited for memory has run (or is queued) by itself. The dashboards show it waiting;
      // this is their trigger to look again (approval_retry.js concludes it from GitHub's state).
      if (payload?.by === 'memory-queue') announceThisMac('memory-queue run finished')
    }
    return
  }

  // req.url === '/deny'
  const { action, pr_url: prUrl, ticket_number: ticketNumber, reasons, comment } = payload
  const { status, body, error } = await handleDenyRequest({ action, prUrl, ticketNumber, reasons, comment }, promisify(execFile))
  if (error) {
    appendError({ source: 'webhook:deny', message: error, raw: error })
  }
  res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body))
})

// marvin#762/#940: tell this Mac's dashboard and the other Macs' that this one can merge (or just merged a waiting
// approval): each runs one pass over the approvals it saved. A trigger, never a timer.
function announceThisMac(why) {
  return announceMergeHost({
    machineId,
    localRefreshUrl: DASHBOARD_REFRESH_URL,
    peers: peerHosts(),
    post: (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(5000) })
  }).then(({ told, of }) => console.log(`[merge-host] ${why}: told ${told} of ${of}`)).catch(() => { /* best effort */ })
}

const rebuildCheck = createRebuildCheckTrigger()
// #998: a merge's end restarts this server (when its code changed) only once it is idle: no merge or post-merge job in
// any repo, no merge in the in-flight record, nothing the queue runner is merging. Read when the quiet window ends.
const webhookRestartCheck = createWebhookRestartCheckTrigger({
  busy: () => repoJobsBusy() || Object.keys(inflight.read()).length > 0 || Object.values(mergeQueue.snapshot() || {}).some((r) => r.running)
})

// marvin#568: which Mac runs the merges (shown on the card), and the in-flight record a restart reads.
const machineId = resolveDeviceId()
const inflight = createInflightStore()
const mergeLatch = createMergeLatch()
// marvin#231 follow-up: each merge's progress, kept for GET /merge-progress, and its stage events sent to the other Macs.
const liveMerges = createLiveMerges()
const relayStage = createStageRelay({
  peers: () => peerHosts(),
  post: (url, body, { timeoutMs, headers }) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body), signal: AbortSignal.timeout(timeoutMs) }),
  log: (m) => console.warn(m)
})
// ADR 0075: webhook deduplication and relay for GitHub push notifications (real-time triggers over polling).
const webhookDedup = createDeliveryDedup()
const githubChangeRelay = createChangeRelay({
  peers: () => peerHosts(),
  post: (url, body, { timeoutMs }) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(timeoutMs) })
})
const repoOfPr = (url) => (String(url).match(/github\.com\/([^/]+\/[^/]+)\/pull\//) || [])[1] || null

// One merge through the existing gate, exactly as an Approve ran it before the queue (marvin#568 stages, #845 memory,
// #940 the merge mark): { status, body }. `reply` is the Approve still waiting for its answer, when there is one; a
// merge the queue starts by itself is followed through the refresh pings instead (this Mac's dashboard, and the
// other Macs' through their own reads of /merge-queue).
async function runMerge(prUrl, { by = 'you', reply = null } = {}) {
  const valid = typeof prUrl === 'string' && prUrl.startsWith('https://github.com/')
  if (valid && !mergeLatch.take(prUrl)) return { status: 409, body: alreadyMergingBody(machineId) }
  try {
    const tracker = valid ? createMergeTracker({
      url: prUrl,
      repo: repoOfPr(prUrl),
      machineId,
      inflight,
      measure: () => machineLoad(),
      estimate: (repo, gated) => estimateMergeMs(repo, gated),
      record: recordMergeDuration,
      emit: (() => {
        // This Mac's dashboard, and (marvin#231 follow-up) every other Mac's through its webhook: the same message, so a
        // merge the queue or the phone started shows its stage strip wherever MR Review is open. Never awaited.
        const fanOut = stageFanOut({
          url: prUrl,
          machineId,
          live: liveMerges,
          local: (merge) => forwardRefreshPing(DASHBOARD_REFRESH_URL, (url) => postJson(url, { topics: ['merge'], source: 'merge', merge })),
          relay: relayStage
        })
        return (event, progress) => {
          reply?.event(event)
          fanOut(event, progress)
        }
      })()
    }) : null
    tracker?.start(mergesAhead(prUrl))
    try {
      // mergePr() returning normally covers both a real merge (merged: true) and G-Eskayo/marvin#91's merge-time gate
      // routing the ticket to re-engagement instead (merged: false, reengaged: true): an expected outcome, a 200.
      // P5: the preflight's seven reads of this PR share one (pr_snapshot.js); merge.js and its checks are unchanged.
      // marvin#940: marked as a merge from here to its end, so new helpers wait and other test runs let it go first;
      // its end kicks the memory guard's queue (a merge ending may let the next queued item start).
      const result = await withMergeMark(() => mergePr(prUrl, snapshotExec(prUrl, execWithGroupTimeout), undefined, undefined, undefined, undefined, undefined, undefined, {
        baselineFails: (names) => baselineFailsOnMain(names),
        progress: tracker ? tracker.progress : undefined,
        loadNow: () => ({ ...machineLoad(), id: machineId }),
        // A nearly full disk gets the cleanup sweep's rebuildable trims once before the gate refuses (2026-10-28).
        diskFirstAid: () => runDiskFirstAid(),
        // marvin#845: no rebase + retest while memory pressure is at warn or critical; this Approve is queued instead.
        memoryCheck: (url) => memoryGuardCheck(url, PORT)
      }))
      tracker?.finish(result)
      if (result?.merged) appendMerge(prUrl, by === 'auto' ? 'auto' : 'you')
      else if (result?.reengaged) console.error(approveErrorLine(prUrl, { error: `${result.code || 'SENT_BACK'} at ${result.stage || 'gate'}: ${String(result.reason || 'sent back for rework').split('\n')[0].slice(0, 200)}` }))
      return { status: 200, body: result }
    } catch (err) {
      // Structured: code, stage, retryable, action, remediation -- so the dashboard can say what broke and the pipeline
      // can act on it (see failure.js). Recorded in the refusal log (#215) and the error log.
      const { status, body } = failureResponse(err)
      tracker?.fail(body)
      console.error(approveErrorLine(prUrl, body))
      await recordApproveError(prUrl, body)
      appendError({ source: 'webhook:approve', message: `Approve refused for ${prUrl}`, raw: body.error })
      return { status, body }
    }
  } finally {
    if (valid) mergeLatch.release(prUrl)
  }
}

// What an Approve that is not run straight away is told: it is in the queue, where, and what it waits for.
function queuedBody(prUrl, entry) {
  return { merged: false, mergeQueued: true, url: prUrl, state: entry?.state || 'queued', position: entry?.position ?? null,
    reason: entry?.reason || 'queued', waitsFor: entry?.waitsFor ?? null }
}

// marvin#231: the queue and what it reads. Answered-but-unbuilt Decisions are re-read on triggers (startup, an Approve,
// a GitHub change on a repo with something queued), never on a timer.
const execAsync = promisify(execFile)
const unbuiltCache = createUnbuiltCache({ exec: execAsync, log: (m) => console.warn(m) })
const requestFollowUp = createFollowUpRequester({ exec: execAsync, log: (m) => console.log(m) })
const fixTickets = createFixTicketsCache({ exec: execAsync, owners: () => [...new Set(readRegistry().map((b) => String(b.repo).split('/')[0]).filter(Boolean))], log: (m) => console.warn(m) })
// Everything MR Review reads from here besides the queue: refreshed together on each trigger.
const refreshFacts = () => Promise.all([unbuiltCache.refresh(), fixTickets.refresh()])
const triggeredResolver = new Map() // url -> head sha the conflict resolver was started for
const queueStore = createQueueStore()
const mergeQueue = createMergeQueue({
  store: queueStore,
  load: createQueueLoader({ exec: execAsync, unbuilt: () => unbuiltCache.get(), baseOf: createBaseLookup({ exec: execAsync }) }),
  // marvin#343: a PR the auto-merge executor queued is re-checked right before it merges, and recorded as 'auto'.
  run: async (url, attach, item) => {
    attach?.ran()
    const { status, body } = await runQueued(url, item, { merge: (u, by) => runMerge(u, { by, reply: attach?.reply || null }) })
    if (attach) attach.reply.result(status, body)
    return status === 200 ? { result: body } : { body }
  },
  // The merge's after-steps run in the repo's job line (stacked PRs moved onto main, the others conflict-checked):
  // the next decision waits for them, so a stacked PR is seen on main, not as an orphan.
  // #998: then a merge-ending webhook-restart check (restartAfterRun), which waits until nothing is merging.
  afterRun: restartAfterRun((repo) => repoJobsDone(repo), webhookRestartCheck),
  onWaiting: (repo, pr, entry) => {
    if (entry.unbuilt) requestFollowUp(repo, pr.number)
    // A conflict goes to the #230 resolver, which the ticket scan runs (conflict_repair.py): started once per commit.
    if (entry.conflict && !pr.repairFailed && triggeredResolver.get(pr.url) !== pr.headRefOid) {
      triggeredResolver.set(pr.url, pr.headRefOid)
      try { triggerTicketPipeline() } catch { /* the hourly scan gets it */ }
    }
  },
  // marvin#1183: held on one conflicting commit for a day, so the resolver couldn't fix it: tell the owner, once.
  onStuck: (repo, pr, { since }) => {
    const days = Math.max(1, Math.round((Date.now() - since) / 86_400_000))
    const notify = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..', '..', 'lib', 'notify.py')
    const venv = path.resolve(path.dirname(notify), '..', 'venv', 'bin', 'python')
    const code = 'import sys; sys.path.insert(0, sys.argv[1]); import notify; notify.notify(sys.argv[2], sys.argv[3], sys.argv[4])'
    execFile(venv, ['-c', code, path.dirname(notify), `#${pr.number} is stuck on a conflict`,
      `${repo} #${pr.number} has waited ${days} day${days === 1 ? '' : 's'} in the merge queue on a conflict the resolver couldn't fix. It needs main merged in by hand.`,
      pr.url], { timeout: 30_000 }, () => {})
  },
  log: (m) => console.log(m)
})
// The check watch (marvin#555) for queued PRs only: their checks finishing is a trigger. Nothing queued: no requests.
function queuedPendingHeads() {
  const heads = []
  for (const repo of Object.keys(mergeQueue.snapshot())) {
    const view = mergeQueue.view(repo)
    if (!view) continue
    for (const pr of view.prs || []) if (view.entries[pr.url]?.queued) heads.push(...pendingCheckHeads(repo, [pr]))
    // Also watch main's own CI status so a change in main's CI pings mergeQueue.kick() promptly
    if (repo === engineRepo() && view.main?.headSha) {
      heads.push({ repo, sha: view.main.headSha, checkRuns: '', statuses: '' })
    }
  }
  return heads
}

// marvin#1731: set at startup (below), read by onRepoChanged. Module scope, so a change reported before or after
// startup reads null or the real one: as consts inside the startup callback they were "not defined" here, and every
// GitHub change crashed the merge server (2026-12-04 to 2026-12-12).
let githubFeed = null
let supportSync = () => {}

// Extracted handler for repository changes (GitHub webhook or gh-watch): refreshes facts, kicks merge queue, notifies dashboards.
// Shared by /github-webhook, /github-webhook-relay, and gh_watch's change-detector (the ETag backstop).
function onRepoChanged(repo) {
  if (supportRepos().includes(repo)) {
    console.log(`[gh-watch] support change on ${repo} at ${new Date().toISOString()}`)
    supportSync(repo)
    return
  }
  console.log(`[gh-watch] change detected on ${repo} at ${new Date().toISOString()}`)
  githubFeed?.refresh(repo)
  if (rebuildCheck(repo)) console.log(`[rebuild-check] started for ${repo}`) // #443: any merge path updates the app
  if (webhookRestartCheck()) console.log(`[webhook-restart-check] started`)
  // marvin#231: a PR updated, a ticket labelled, main's CI opening or closing its main-red ticket: the queue looks
  // again (answers first, so a just-built PR is seen built).
  refreshFacts().finally(() => mergeQueue.kick(repo).catch(() => {}))
  forwardRefreshPing(DASHBOARD_REFRESH_URL, (url) => postJson(url, { topics: ['activity', 'mr'], source: `github:${repo}` }))
  forwardRefreshPing(MOBILE_REFRESH_URL, postJson)
}

server.listen(PORT, () => {
  console.log(`MR-approval webhook listening on http://localhost:${PORT}/approve`)
  console.log(`GitHub credential source: ${ghTokenSource}`)

  // A merge that was running when the last process died is over: say so now (log + one event to an open dashboard
  // here), instead of its card reading "Merging…" until the 45-minute limit. It is automatically resumed in the queue
  // so it merges as soon as the gate can run it from GitHub's current state.
  for (const { url, event } of takeInterruptedMerges()) {
    const repo = repoOfPr(url)
    if (repo) queueStore.resume(repo, url)
    forwardRefreshPing(DASHBOARD_REFRESH_URL, (u) => postJson(u, { topics: ['merge'], source: 'merge', merge: { url, event } }))
  }
  // marvin#866: ...and that merge's temporary clone (~660 MB) died with it, its finally never ran. Clear every clone no
  // live process owns (merge.js sweepGateClones).
  sweepGateClones({ label: 'startup sweep' }).catch((e) => console.warn(`[merge] startup sweep of gate copies failed: ${e?.message || e}`))

  // marvin#762: this Mac can merge again. Saved approvals (on this Mac's dashboard, and on the other Mac's, which
  // could not reach this one) are retried on this, not on a timer.
  announceThisMac('webhook started')

  // marvin#231: a restart picks the queue up where it was (it is on disk): the facts are read, then each repo with
  // something queued decides again. A merge that was running when the process died is simply run again from GitHub's
  // state (the gate starts from scratch), unless it merged or closed meanwhile (then it leaves the queue).
  refreshFacts().finally(() => mergeQueue.kickAll().catch((e) => console.warn(`[merge-queue] startup: ${e?.message || e}`)))
  startCheckWatch({
    getHeads: () => queuedPendingHeads(),
    probe: createCheckProbe(),
    onChange: (repo) => { mergeQueue.kick(repo).catch(() => {}) }
  })

  // Trigger source for GitHub-side changes to any board repo: tell an open dashboard on this
  // machine what changed the moment it does (best-effort, like /mr-ready).
  // Support repos (ADR 0073) ride the same detector: a change re-syncs the support cache, and on a helper install the
  // helper's MARVIN takes each request that has just been escalated to it. Once now, so the cache exists at startup.
  supportSync = createSupportSync()
  if (supportRepos().length) supportSync('startup')
  // marvin#954: mac-mini-2012 holds no GitHub credential (ADR 0069); the primary writes what it sees for the box to
  // copy over its read-only observer key (github_feed_writer.js). Driven by this watch, never by a timer of its own.
  const feedOn = process.env.MARVIN_GITHUB_FEED ? process.env.MARVIN_GITHUB_FEED === '1' : isPrimaryHost()
  githubFeed = feedOn
    ? createGithubFeedWriter({
        repos: () => readRegistry().map((b) => b.repo),
        gh: async (args) => (await promisify(execFile)('gh', args, { maxBuffer: 50 * 1024 * 1024 })).stdout,
        host: machineId
      })
    : null
  if (githubFeed) {
    githubFeed.refreshAll().then(() => console.log('[github-feed] written for the box'))
    // A PR's checks starting or finishing is not an issue update: watch the feed's own pending commits (ETag, free
    // when unchanged), as the dashboard does for its list (marvin#555).
    startCheckWatch({
      getHeads: () => githubFeed.pendingHeads(),
      probe: createCheckProbe(),
      onChange: (repo) => githubFeed.refresh(repo, { prsOnly: true }),
      skip: () => Date.now() < gateCooldownUntil()
    })
  }
  startChangeWatch({
    onTick: (answered) => githubFeed?.alive(answered),
    getRepos: () => [...new Set([...readRegistry().map((b) => b.repo), ...supportRepos()])],
    probe: createGithubProbe(),
    ping: onRepoChanged
  })
})
