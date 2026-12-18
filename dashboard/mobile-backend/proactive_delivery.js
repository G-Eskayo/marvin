export function createProactiveDelivery(opts = {}) {
  const { threadStore, apnsSender, loadDeviceTokens } = opts

  if (!threadStore || !apnsSender || !loadDeviceTokens) {
    throw new Error('threadStore, apnsSender, and loadDeviceTokens are required')
  }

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

    // One delivery per collapseId, ever: the thread store is the record (it survives restarts and has no window),
    // so a retry minutes later or after a restart is not pushed or appended twice (#162 review).
    if (collapseId) {
      const existing = threadStore.findByClientId(collapseId)
      if (existing) {
        return { sent: 0, failed: 0, results: [], deduplicated: true, messageId: existing.id }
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
    }

    return { sent, failed, results, messageId: threadMessage?.id }
  }

  return { deliver }
}
