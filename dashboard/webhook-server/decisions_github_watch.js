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

// Two answer sets are the same decisions: same ids, same choices (order-free), same free text.
export function sameAnswers(a, b) {
  const norm = (x) => {
    const out = {}
    for (const [id, v] of Object.entries(x && typeof x === 'object' ? x : {})) {
      const choices = Array.isArray(v?.choices) ? [...v.choices].map(String).sort() : []
      const text = typeof v?.text === 'string' ? v.text.trim() : ''
      if (choices.length || text) out[id] = { choices, text }
    }
    return JSON.stringify(Object.keys(out).sort().map((k) => [k, out[k]]))
  }
  return norm(a) === norm(b)
}

const MOVE_ARGS = (repo, n) => ['issue', 'edit', String(n), '--repo', repo, '--remove-label', 'needs-info', '--add-label', 'ready-for-agent']
const firstLine = (e) => String(e?.stderr || e?.message || e).split('\n')[0]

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
    if (result.errors) return { acted: false, failed: true, reason: 'GraphQL error: ' + result.errors[0]?.message }
    fresh = result.data?.repository?.issue
  } catch (err) {
    return { acted: false, failed: true, reason: 'could not re-read issue: ' + String(err?.message || err) }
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

  // A record for exactly these answers is already posted (#1536 review): never a second comment. If the ticket still
  // says needs-info, the label move failed after the comment posted: retry just the move. A record for OTHER answers
  // (a second round of decisions, new ids) doesn't count: those answers are recorded below like the first ones.
  if (latest.present && sameAnswers(latest.answers, currentAnswers)) {
    if (currentPending.length) return { acted: false, reason: 'record comment already posted' }
    try {
      await exec('gh', MOVE_ARGS(repo, issue.number))
      return { acted: true, reason: 'record already posted; moved the ticket to ready-for-agent' }
    } catch (err) {
      return { acted: false, failed: true, reason: `record posted, but moving the ticket to ready-for-agent failed again: ${firstLine(err)}` }
    }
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

    if (!recordResult.commentUrl) {
      return { acted: false, failed: true, reason: 'recordAnswers failed: ' + (recordResult.commentError || recordResult.labelError || 'unknown error') }
    }

    // Post-act dedupe: an earlier scan may have posted the same record. Only true duplicates (a record comment with
    // these same answers) go, keeping the newest; a record of other answers (an earlier round) is history and stays.
    try {
      const checkQuery = `query {
        repository(owner: "${repo.split('/')[0]}", name: "${repo.split('/')[1]}") {
          issue(number: ${issue.number}) {
            comments(last: 100) { nodes { author { login } body id } }
          }
        }
      }`
      const { stdout: checkStdout } = await exec('gh', ['api', 'graphql', '-f', `query=${checkQuery}`])
      const freshComments = JSON.parse(checkStdout).data?.repository?.issue?.comments?.nodes || []
      const duplicates = freshComments.filter((c) => c?.author?.login === ownerLogin && c?.body?.includes('### Decisions from the owner') &&
        sameAnswers(latestRecordComment([c], ownerLogin).answers, currentAnswers))
      for (const c of duplicates.slice(0, -1)) {   // comments(last:) is oldest first: keep the last
        if (!c.id) continue
        try {
          await exec('gh', ['api', 'graphql', '-f', `mutation=mutation{deleteIssueComment(input:{id:"${c.id}"}){clientMutationId}}`])
        } catch { /* the record is posted; a leftover duplicate is harmless */ }
      }
    } catch { /* dedupe failing is not a failure: the record comment was posted */ }

    if (recordResult.labelError) return { acted: false, failed: true, reason: `record posted, but ${recordResult.labelError}` }
    return { acted: true, reason: 'posted record comment' }
  }

  return { acted: false, reason: 'no action needed' }
}

// Create the owner decisions watcher: { onRepoChange(repo) }.
export function createOwnerDecisionsWatch({ exec, skip = () => false, handle = handleIssue }) {
  const inFlight = new Map() // repo -> Promise
  // `${repo}#${number}` -> the updatedAt last handled without failing (#1536 review): per issue, because search is
  // eventually consistent (a late-indexed edit can carry an older updatedAt than another issue's), and only after a
  // success, so a failed or thrown handling is tried again on the next scan.
  const lastSeen = new Map()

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
        for (const rawIssue of issues) {
          if (!rawIssue || !rawIssue.number) continue
          const key = `${repo}#${rawIssue.number}`
          const updatedAt = new Date(rawIssue.updatedAt).getTime()
          if (lastSeen.has(key) && updatedAt <= lastSeen.get(key)) continue
          try {
            const result = await handle({ repo, issue: { number: rawIssue.number }, ownerLogin }, { exec })
            console.log(`[decisions-watch] ${repo}#${rawIssue.number}: ${result?.reason}`)
            if (!result?.failed && Number.isFinite(updatedAt)) lastSeen.set(key, updatedAt)
          } catch (err) {
            console.warn(`[decisions-watch] ${repo}#${rawIssue.number} failed:`, err?.message || err)
          }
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
