import { createServer } from 'http'
import { execFile } from 'child_process'
import { promisify } from 'util'
import { homedir } from 'os'
import path from 'path'
import { fileURLToPath } from 'url'
import { whois, loadAllowlist, isAllowed } from './device_gate.js'
import { createDashboardApiRouter } from './dashboard_api.js'
import { createDashboardGhApiRouter } from './dashboard_gh_api.js'
import { createChatApiRouter } from './chat_api.js'
import { createOfflineBatchApiRouter } from './offline_batch_api.js'
import { createThreadStore } from './thread_store.js'
import { createPendingActionsStore } from './pending_actions.js'
import { createPermissionApiRouter } from './permission_api.js'
import { createLiveChannel } from './live_channel.js'
import { createLiveApiRouter } from './live_api.js'
import { createActionsApiRouter } from './actions_api.js'
import { createVoiceApiRouter, createVoiceApprovalHandler } from './voice_api.js'
import { warmFastBrain } from './fast_brain.js'
import { postJson } from './post_json.js'
import { createApnsSender } from './apns_sender.js'
import { loadPushTokens } from './push_token_store.js'
import { createProactiveDelivery } from './proactive_delivery.js'
import { startDeliverServer } from './deliver_api.js'
import { postTicketInput } from '../electron/main/ticket_input.js'
import { approveMr, denyMr } from '../electron/main/mr_review.js'
import { resolveServiceDefaults } from '../electron/main/device_identity.js'

const execFileP = promisify(execFile)

const TAILSCALE_BIN = '/Applications/Tailscale.app/Contents/MacOS/Tailscale'
const PORT = process.env.PORT || 7880
const DELIVER_PORT = process.env.MARVIN_MOBILE_DELIVER_PORT || 7882
const ALLOWLIST_PATH = path.join(homedir(), '.claude', 'mobile-allowlist.json')
const PUSH_TOKENS_PATH = path.join(homedir(), '.claude', 'mobile-push-tokens.json')

// Resolve webhook URLs the same way Electron does (ADR 0032)
const { host: defaultWebhookHost } = resolveServiceDefaults()
const MR_WEBHOOK_URL = process.env.MARVIN_MR_WEBHOOK_URL || `http://${defaultWebhookHost}:7878/approve`
const MR_DENY_WEBHOOK_URL = process.env.MARVIN_MR_DENY_WEBHOOK_URL || `http://${defaultWebhookHost}:7878/deny`

// APNS configuration from environment
const APNS_KEY_ID = process.env.APNS_KEY_ID
const APNS_TEAM_ID = process.env.APNS_TEAM_ID
const APNS_BUNDLE_ID = process.env.APNS_BUNDLE_ID
const APNS_HOST = process.env.APNS_HOST || 'api.push.apple.com'
const APNS_KEY_PATH = process.env.APNS_KEY_PATH

// Resolve this machine's Tailscale IPv4 address. Fails loud and exits non-zero if unresolvable.
async function resolveTailscaleIp() {
  try {
    const { stdout } = await execFileP(TAILSCALE_BIN, ['ip', '-4'])
    const ip = stdout.trim()
    if (!ip) {
      console.error('ERROR: tailscale ip -4 returned empty')
      process.exit(1)
    }
    console.log(`Resolved Tailscale IPv4: ${ip}`)
    return ip
  } catch (err) {
    console.error(`ERROR: Failed to resolve Tailscale IPv4: ${err.message}`)
    process.exit(1)
  }
}

// Uptime in seconds since this process started.
const startTime = Date.now()
function getUptimeSeconds() {
  return Math.floor((Date.now() - startTime) / 1000)
}

const dashboardApiRouter = createDashboardApiRouter()
const dashboardGhApiRouter = createDashboardGhApiRouter({ mrWebhookUrl: MR_WEBHOOK_URL, watchChecks: true })
const threadStore = createThreadStore()
const chatApiRouter = createChatApiRouter({ threadStore })
const offlineBatchApiRouter = createOfflineBatchApiRouter({ threadStore })
const pendingActionStore = createPendingActionsStore()
// A voice request confirmed on the phone (Face ID, then /pending-actions/resolve) runs as a Thread turn (ADR 0075)
const onVoiceResolved = createVoiceApprovalHandler({ threadStore })
const permissionApiRouter = createPermissionApiRouter({ pendingActionStore, onResolved: onVoiceResolved })
// The voice endpoint: POST /voice, POST /voice/timing (ADR 0075)
const voiceApiRouter = createVoiceApiRouter({ threadStore, pendingActionStore })
const liveChannel = createLiveChannel()
const liveApiRouter = createLiveApiRouter(liveChannel)

// APNS and proactive delivery setup (optional if APNS keys are configured)
let apnsSender = null
let proactiveDelivery = null
if (APNS_KEY_ID && APNS_TEAM_ID && APNS_BUNDLE_ID && APNS_KEY_PATH) {
  apnsSender = createApnsSender({
    keyId: APNS_KEY_ID,
    teamId: APNS_TEAM_ID,
    bundleId: APNS_BUNDLE_ID,
    host: APNS_HOST,
    keyPath: APNS_KEY_PATH
  })
  proactiveDelivery = createProactiveDelivery({
    threadStore,
    apnsSender,
    loadDeviceTokens: () => loadPushTokens(PUSH_TOKENS_PATH)
  })
}

// Actions API: confirmed-gated write operations (ticket reply, MR approve/deny)
const actionsApiRouter = createActionsApiRouter({
  postTicketInputFn: postTicketInput,
  approveMrFn: (prUrl, post) => approveMr(prUrl, MR_WEBHOOK_URL, post),
  denyMrFn: (payload, post) => denyMr(payload, MR_DENY_WEBHOOK_URL, post),
  postJson
})

const server = createServer(async (req, res) => {
  // Device gate: check allowlist
  const ip = req.socket.remoteAddress || req.connection.remoteAddress
  const peer = await whois(ip)
  const allowlist = loadAllowlist(ALLOWLIST_PATH)
  const allowed = isAllowed(peer, allowlist)

  if (!allowed) {
    res.writeHead(403, { 'Content-Type': 'application/json' }).end(
      JSON.stringify({ ok: false, error: 'not allowlisted' })
    )
    return
  }

  // Route through permission API
  let handled = await permissionApiRouter(req, res)
  if (handled) return

  // Route through the voice endpoint
  handled = await voiceApiRouter(req, res)
  if (handled) return

  // Route through actions API (ticket reply, MR approve/deny)
  handled = await actionsApiRouter(req, res)
  if (handled) return

  // Route through dashboard API
  handled = await dashboardApiRouter(req, res)
  if (handled) return

  // Route through dashboard GitHub API (board/MR/relations routes)
  handled = await dashboardGhApiRouter(req, res)
  if (handled) return

  // Route through chat API
  handled = await chatApiRouter(req, res)
  if (handled) return

  // Route through offline batch API
  handled = await offlineBatchApiRouter(req, res)
  if (handled) return

  // Route through live API
  handled = await liveApiRouter(req, res)
  if (handled) return

  // Single endpoint: GET /status
  if (req.method === 'GET' && req.url === '/status') {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(
      JSON.stringify({
        ok: true,
        status: 'up',
        uptimeSeconds: getUptimeSeconds(),
        version: '1.0.0'
      })
    )
    return
  }

  // 404 for unmatched routes
  res.writeHead(404).end()
})

// Start deliver server if APNS is configured
if (proactiveDelivery) {
  await startDeliverServer(
    (message, urgency) => proactiveDelivery.deliver(message, urgency),
    { port: DELIVER_PORT, host: '127.0.0.1' }
  )
}

// Resolve Tailscale IP and start listening
const tailscaleIp = await resolveTailscaleIp()
server.listen(PORT, tailscaleIp, () => {
  console.log(`Mobile backend listening on http://${tailscaleIp}:${PORT}/status`)
})

// Load the fast brain now so the first spoken turn isn't a cold start (ADR 0075 point 5)
warmFastBrain().then((ok) => console.log(`Voice fast brain ${ok ? 'warm' : 'not reachable (turns will go to the deep brain)'}`))
