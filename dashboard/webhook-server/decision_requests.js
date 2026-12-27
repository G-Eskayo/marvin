import { createHash } from 'crypto'
import { releaseClaim, tagForReengagement } from './deny.js'

// Marker comment to distinguish a decision-request from a deny/feedback comment.
// This is posted to the PR when the owner answers Decisions with requestFlags set.
const DECISION_REQUEST_MARKER = 'Decisions requested from the owner'

export function isRequest(markerBody) {
  if (!markerBody || typeof markerBody !== 'string') return false
  return markerBody.includes(DECISION_REQUEST_MARKER)
}

// Idempotency key: same (prUrl, ticketNumber, questions) hash means same request.
export function requestHash(prUrl, ticketNumber, questions = []) {
  const content = `${prUrl}|${ticketNumber}|${questions.sort().join(',')}`
  return createHash('sha256').update(content).digest('hex')
}

// Queue a decision request for follow-up. The request includes which questions
// asked for rework (requestFlags) so the backend can coordinate with the pipeline.
// Idempotency: if the same (prUrl, ticketNumber, questions) is queued again, skip it.
// Before posting marker comments, check if one already exists on the PR.
// Check if a decision request marker already exists on the PR, to provide idempotency based on GitHub state.
async function markerAlreadyExists(prUrl, exec) {
  try {
    const { stdout } = await exec('gh', ['pr', 'view', prUrl, '--json', 'comments'])
    const data = JSON.parse(stdout)
    if (!Array.isArray(data.comments)) return false
    for (const comment of data.comments) {
      if (comment?.body && isRequest(comment.body)) {
        return true
      }
    }
    return false
  } catch {
    // If we can't check, assume it doesn't exist and proceed (best effort).
    return false
  }
}

export async function queueDecisionRequest(
  { prUrl, ticketNumber, questions = [], requestedFrom = null, ticketRepo = null },
  { exec = null, store = null } = {}
) {
  if (!prUrl || !Array.isArray(questions) || questions.length === 0) {
    return { queued: false, error: 'missing prUrl or no questions marked for request' }
  }

  const hash = requestHash(prUrl, ticketNumber, questions)

  // Extract repo from PR URL for marker comments.
  const repoMatch = prUrl.match(/github\.com\/([^/]+\/[^/]+)/)
  const prRepo = repoMatch ? repoMatch[1] : null
  if (!prRepo) {
    return { queued: false, error: 'Could not extract repo from PR URL' }
  }

  const markerBody = `${DECISION_REQUEST_MARKER}.\n\nRequested decisions: ${questions.join(', ')}.`

  if (!exec) {
    return { queued: false, error: 'exec function not provided' }
  }

  // Check if the marker already exists on the PR (idempotency based on GitHub state, not in-memory cache).
  const exists = await markerAlreadyExists(prUrl, exec)
  if (exists) {
    return { queued: true, duplicate: true, hash }
  }

  // Track whether all critical operations succeeded.
  let prCommentPosted = false
  let ticketCommentPosted = false
  let labelAndClaimDone = false

  try {
    // Post marker comment to the PR.
    await exec('gh', ['pr', 'comment', prUrl, '--body', markerBody])
    prCommentPosted = true

    // Post marker comment to the ticket if present, using the correct repo (or PR repo if not specified).
    if (ticketNumber) {
      const targetRepo = ticketRepo || prRepo
      try {
        await exec('gh', ['issue', 'comment', String(ticketNumber), '--repo', targetRepo, '--body', markerBody])
        ticketCommentPosted = true
      } catch (err) {
        // If we can't post to the ticket, record the error but continue to labels.
        return { queued: false, error: `Failed to post comment to ticket: ${String(err?.message || err)}` }
      }

      // Apply the needs-reengagement label and release any claim on the ticket.
      try {
        await releaseClaim(ticketNumber, exec, targetRepo)
        await tagForReengagement(ticketNumber, exec, targetRepo)
        labelAndClaimDone = true
      } catch (err) {
        // Both label operations failed; report failure. Don't report as queued when labels didn't apply.
        return { queued: false, error: `Failed to apply needs-reengagement label: ${String(err?.message || err)}` }
      }
    }
  } catch (err) {
    // If PR comment failed, nothing was queued.
    return { queued: false, error: `Failed to post marker comment to PR: ${String(err?.message || err)}` }
  }

  // Only record as queued if everything that needed to happen succeeded.
  if (!prCommentPosted) {
    return { queued: false, error: 'Failed to post marker comment to PR' }
  }

  if (ticketNumber && !ticketCommentPosted) {
    return { queued: false, error: 'Failed to post marker comment to ticket' }
  }

  if (ticketNumber && !labelAndClaimDone) {
    return { queued: false, error: 'Failed to apply labels to ticket' }
  }

  // Note: store parameter is deprecated; we now use GitHub as the source of truth for idempotency.
  // Keep store code for backward compatibility with tests, but it's no longer relied upon.

  return { queued: true, hash }
}
