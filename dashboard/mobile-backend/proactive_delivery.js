export function createProactiveDelivery(opts = {}) {
  const { threadStore, apnsSender, loadDeviceTokens } = opts

  if (!threadStore || !apnsSender || !loadDeviceTokens) {
    throw new Error('threadStore, apnsSender, and loadDeviceTokens are required')
  }

  // Dedupe state: { collapseId: { timestamp, messageId } } to allow repeated messages after time window
  const DEDUPE_WINDOW_MS = 60 * 1000 // 1 minute: allow retries within window, block duplicates after
  const dedupeCache = {}

  // Deliver a message to all registered tokens, with thread append and per-token failure isolation
  async function deliver(message, urgency = 'normal') {
    const { title, body, collapseId } = message

    if (!title || !body) {
      throw new Error('title and body are required')
    }

    // Truncate to reasonable limits
    const finalTitle = String(title).slice(0, 200)
    const finalBody = String(body).slice(0, 200)

    // Load all registered device tokens
    const tokens = loadDeviceTokens()
    if (tokens.length === 0) {
      return { sent: 0, failed: 0, results: [] }
    }

    // Check for duplicate message: if collapseId was sent recently and at least one succeeded, skip this one
    const now = Date.now()
    if (collapseId && dedupeCache[collapseId]) {
      const cached = dedupeCache[collapseId]
      if (now - cached.timestamp < DEDUPE_WINDOW_MS && cached.messageId) {
        return { sent: 0, failed: 0, results: [], deduplicated: true }
      }
    }

    // Fan out to all tokens, isolating per-token failures
    const results = []
    let sent = 0
    let failed = 0

    for (const token of tokens) {
      try {
        await apnsSender.send({
          deviceToken: token,
          title: finalTitle,
          body: finalBody,
          collapseId
        })
        results.push({ token: token.slice(-8), status: 'sent' })
        sent++
      } catch (err) {
        results.push({ token: token.slice(-8), status: 'failed', error: err.message })
        failed++
      }
    }

    // Only append and record dedupe state after at least one send succeeded
    let threadMessage = null
    if (sent > 0) {
      threadMessage = threadStore.append({
        source: 'proactive',
        role: 'assistant',
        text: `${finalTitle}: ${finalBody}`,
        clientId: collapseId || null
      })
      if (collapseId) {
        dedupeCache[collapseId] = { timestamp: now, messageId: threadMessage.id }
      }
    }

    return { sent, failed, results, messageId: threadMessage?.id }
  }

  return { deliver }
}
