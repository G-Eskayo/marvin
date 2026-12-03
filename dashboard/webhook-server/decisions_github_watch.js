import { parseDecisions, overTickedQuestions, answersFromParsed, pendingDecisions } from './decisions.js'
import { recordAnswers } from '../electron/main/decisions_submit.js'

// Parse a "Decisions from the owner" comment, extracting the machine-readable JSON block.
function parseOwnerComment(text) {
  if (typeof text !== 'string') return { present: false }
  const match = text.match(/```marvin-decisions\n([\s\S]*?)\n```/)
  if (!match) return { present: false }
  try {
    const json = JSON.parse(match[1])
    return { present: true, answers: json.answers || {} }
  } catch {
    return { present: false }
  }
}

// The most recent "Decisions from the owner" comment by the owner account, parsed.
export function latestRecordComment(comments, ownerLogin) {
  if (!Array.isArray(comments)) return { present: false }
  for (let i = comments.length - 1; i >= 0; i--) {
    const c = comments[i]
    if (c?.author?.login === ownerLogin && c?.body?.includes('### Decisions from the owner')) {
      return parseOwnerComment(c.body)
    }
  }
  return { present: false }
}

// Check if a comment with the exact text already exists from the owner (exact-text idempotency).
function findExactComment(comments, ownerLogin, text) {
  if (!Array.isArray(comments) || typeof text !== 'string') return false
  return comments.some((c) => c?.author?.login === ownerLogin && c?.body === text)
}

// Legacy: check if a comment with the given heading already exists from the owner (deprecated).
function findExistingComment(comments, ownerLogin, heading) {
  if (!Array.isArray(comments)) return false
  return comments.some((c) => c?.author?.login === ownerLogin && c?.body?.includes(heading))
}

// Comment text for over-ticked single-choice questions.
export function clarifyComment(overTickedQs) {
  if (!Array.isArray(overTickedQs) || !overTickedQs.length) return null
  const list = overTickedQs.map((id) => `- **${id}**`).join('\n')
  return `### Over-ticked decisions\n\nThese single-choice questions have multiple boxes ticked:\n\n${list}\n\nPlease untick all but one per question.`
}

// Comment text for unparsable sections.
export function unparsedComment(problems) {
  if (!Array.isArray(problems) || !problems.length) return null
  const list = problems.map((p) => `- ${p}`).join('\n')
  return `### Decisions section problems\n\nThis section doesn't parse:\n\n${list}\n\nFix and try again.`
}

// Comment text for decisions that were answered but are no longer answered (the description changed).
export function regressedComment(ids) {
  if (!Array.isArray(ids) || !ids.length) return null
  const list = ids.map((id) => `- **${id}**`).join('\n')
  return `### Decisions regressed\n\nYou answered these, but they're no longer answered:\n\n${list}\n\nThe description may have changed. Please re-answer them.`
}

// Re-read an issue fresh from GitHub and handle decision ticking. Returns { acted: boolean, reason: string }.
export async function handleIssue({ repo, issue, ownerLogin }, { exec }) {
  if (!repo || !issue?.number || !ownerLogin) return { acted: false, reason: 'missing repo, issue.number, or ownerLogin' }

  // Re-read the issue fresh: body, labels, comments, author, lastEdit.
  let fresh
  try {
    const query = `query {
      repository(owner: "${repo.split('/')[0]}", name: "${repo.split('/')[1]}") {
        issue(number: ${issue.number}) {
          body
          labels(first: 100) { nodes { name } }
          comments(last: 100) { nodes { author { login } body id } }
          author { login }
          userContentEdits(last: 1) { nodes { editor { login } } }
        }
      }
    }`
    const { stdout } = await exec('gh', ['api', 'graphql', '-f', `query=${query}`])
    const result = JSON.parse(stdout)
    if (result.errors) return { acted: false, reason: 'GraphQL error: ' + result.errors[0]?.message }
    fresh = result.data?.repository?.issue
  } catch (err) {
    return { acted: false, reason: 'could not re-read issue: ' + String(err?.message || err) }
  }

  if (!fresh) return { acted: false, reason: 'issue not found on GitHub' }

  // Editor check: the last edit was by the owner, or absent (body was set by the original author).
  const lastEditor = fresh.userContentEdits?.nodes?.[0]?.editor?.login
  if (lastEditor && lastEditor !== ownerLogin) return { acted: false, reason: 'body was edited by someone else' }

  // Author check: the ticket was opened by the owner.
  if (fresh.author?.login !== ownerLogin) return { acted: false, reason: 'issue was not opened by the owner' }

  // Check that the issue still carries the needs-info label (the trigger for watching it).
  const labels = (fresh.labels?.nodes || []).map((l) => l.name)
  if (!labels.includes('needs-info')) return { acted: false, reason: 'issue no longer has needs-info label' }

  // Extract comments array from GraphQL connection shape.
  const comments = fresh.comments?.nodes || []

  // Parse the body.
  const parsed = parseDecisions(fresh.body || '')
  if (!parsed.present) return { acted: false, reason: 'no decisions section in issue body' }

  // Check for over-ticked single-choice questions (before checking other parsing problems).
  const overTicked = overTickedQuestions(parsed)
  if (overTicked.length) {
    // Post clarify comment if the exact text is not already there.
    const clarifyText = clarifyComment(overTicked)
    if (clarifyText && !findExactComment(comments, ownerLogin, clarifyText)) {
      await exec('gh', ['issue', 'comment', String(issue.number), '--repo', repo, '--body', clarifyText])
    }
    return { acted: false, reason: 'over-ticked decisions' }
  }

  // Check for other parsing problems.
  if (parsed.problems.length) {
    // Post unparsed comment if the exact text is not already there.
    const unparsedText = unparsedComment(parsed.problems)
    if (unparsedText && !findExactComment(comments, ownerLogin, unparsedText)) {
      await exec('gh', ['issue', 'comment', String(issue.number), '--repo', repo, '--body', unparsedText])
    }
    return { acted: false, reason: 'decisions section unparsable' }
  }

  // Build answers from the current state of the parsed body.
  const currentAnswers = answersFromParsed(parsed)
  const currentPending = pendingDecisions(parsed)

  // Check the latest record comment to see what the owner answered before.
  const latest = latestRecordComment(comments, ownerLogin)

  // If we're here and the latest comment is present, the owner has previously answered.
  // This means the description was edited after the answers were recorded, and some decisions regressed.
  // But recordAnswers moves the ticket to ready-for-agent (removes needs-info), so we should never reach
  // here with latest.present = true in normal operation. Only edge case: failed label move.
  if (latest.present) {
    const previousAnswers = latest.answers || {}
    const regressed = []
    for (const [id, prev] of Object.entries(previousAnswers)) {
      const q = parsed.questions.find((q) => q.id === id)
      if (!q) continue
      // Was it previously answered?
      const prevWasAnswered = prev.choices?.length > 0 || (prev.text && String(prev.text).trim())
      // Is it now NOT answered?
      const nowNotAnswered = !currentAnswers[id]
      if (prevWasAnswered && nowNotAnswered) regressed.push(id)
    }
    if (regressed.length) {
      // Post regressed comment if the exact text is not already there.
      const regressedText = regressedComment(regressed)
      if (regressedText && !findExactComment(comments, ownerLogin, regressedText)) {
        await exec('gh', ['issue', 'comment', String(issue.number), '--repo', repo, '--body', regressedText])
      }
      return { acted: false, reason: 'decisions regressed' }
    }
  }

  // Check that the latest record comment isn't already posted (exact-text idempotency and post-act dedupe).
  if (latest.present) {
    return { acted: false, reason: 'record comment already posted' }
  }

  // All required decisions are answered: call recordAnswers to post the record.
  if (!currentPending.length && Object.keys(currentAnswers).length) {
    const recordResult = await recordAnswers({
      repo,
      n: issue.number,
      issue: { ...fresh, labels: labels.map((name) => ({ name })) },
      parsed,
      answers: currentAnswers,
      pending: currentPending
    }, exec)

    // Check if recordAnswers actually posted the comment and moved the label.
    if (!recordResult.commentUrl) {
      return { acted: false, reason: 'recordAnswers failed: ' + (recordResult.commentError || recordResult.labelError || 'unknown error') }
    }

    // Post-act dedupe: re-read comments and delete any duplicates from earlier scans.
    try {
      const checkQuery = `query {
        repository(owner: "${repo.split('/')[0]}", name: "${repo.split('/')[1]}") {
          issue(number: ${issue.number}) {
            comments(last: 100) { nodes { author { login } body id } }
          }
        }
      }`
      const { stdout: checkStdout } = await exec('gh', ['api', 'graphql', '-f', `query=${checkQuery}`])
      const checkResult = JSON.parse(checkStdout)
      const freshComments = checkResult.data?.repository?.issue?.comments?.nodes || []
      const recordComments = freshComments.filter((c) => c?.author?.login === ownerLogin && c?.body?.includes('### Decisions from the owner'))

      // If more than one record comment exists, delete the older ones (keep only the most recent).
      if (recordComments.length > 1) {
        const sorted = recordComments.sort((a, b) => {
          // Parse the creation timestamps if available, or use reverse order (earlier ones first).
          return 0 // GraphQL doesn't give us createdAt, so keep them as returned (last 100).
        })
        for (let i = 0; i < sorted.length - 1; i++) {
          const oldId = sorted[i].id
          if (oldId) {
            try {
              await exec('gh', ['api', 'graphql', '-f', `mutation=mutation{deleteIssueComment(input:{id:"${oldId}"}){clientMutationId}}`])
            } catch {
              // Ignore deletion errors; the main record comment was posted successfully.
            }
          }
        }
      }
    } catch {
      // If dedupe fails, that's not a critical error; the record comment was posted successfully.
    }

    return { acted: true, reason: 'posted record comment' }
  }

  return { acted: false, reason: 'no action needed' }
}

// Create the owner decisions watcher: { onRepoChange(repo) }.
export function createOwnerDecisionsWatch({ exec, skip = () => false }) {
  const inFlight = new Map() // repo -> Promise
  const lastSeen = new Map() // repo -> updatedAt timestamp

  async function onRepoChange(repo) {
    // Skip if cooldown is active.
    if (skip()) return

    // Skip if already in-flight for this repo (guard must be set BEFORE any async work).
    if (inFlight.has(repo)) return

    // Extract the owner from the repo string (convention: "owner/name" -> owner).
    const ownerLogin = repo.split('/')[0]
    if (!ownerLogin) {
      console.warn(`[decisions-watch] invalid repo format: ${repo}`)
      return
    }

    // Set in-flight guard BEFORE the async operation starts to prevent race and multiple pings during scan.
    const promise = (async () => {
      try {
        const query = `query {
          search(query: "is:issue is:open label:needs-info repo:${repo}", type: ISSUE, first: 100) {
            nodes {
              ... on Issue {
                number
                updatedAt
                body
                labels(first: 100) { nodes { name } }
                comments(last: 100) { nodes { author { login } body id } }
                author { login }
                userContentEdits(last: 1) { nodes { editor { login } } }
              }
            }
          }
        }`
        const { stdout } = await exec('gh', ['api', 'graphql', '-f', `query=${query}`])
        const result = JSON.parse(stdout)
        if (result.errors) {
          console.warn(`[decisions-watch] GraphQL error on ${repo}:`, result.errors[0]?.message)
          return
        }

        const issues = result.data?.search?.nodes || []
        const lastSeenTime = lastSeen.get(repo)
        let maxUpdatedAt = lastSeenTime || 0
        let anySucceeded = false

        for (const rawIssue of issues) {
          if (!rawIssue || !rawIssue.number) continue

          const updatedAt = new Date(rawIssue.updatedAt).getTime()
          if (lastSeenTime && updatedAt <= lastSeenTime) continue

          try {
            const result = await handleIssue({ repo, issue: { number: rawIssue.number }, ownerLogin }, { exec })
            console.log(`[decisions-watch] ${repo}#${rawIssue.number}: ${result.reason}`)
            if (result.acted) anySucceeded = true
          } catch (err) {
            console.warn(`[decisions-watch] ${repo}#${rawIssue.number} failed:`, err?.message || err)
          }

          // Track the max updatedAt, but only advance lastSeen after we've tried all issues.
          maxUpdatedAt = Math.max(maxUpdatedAt, updatedAt)
        }

        // Update lastSeen only after all issues have been processed without critical errors.
        // If there were no issues to process, still advance lastSeen to avoid retrying.
        if (maxUpdatedAt > (lastSeenTime || 0)) {
          lastSeen.set(repo, maxUpdatedAt)
        }
      } catch (err) {
        console.warn(`[decisions-watch] fetch failed on ${repo}:`, err?.message || err)
      } finally {
        inFlight.delete(repo)
      }
    })()

    inFlight.set(repo, promise)
    return promise
  }

  return { onRepoChange }
}
