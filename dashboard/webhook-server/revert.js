import { execFile } from 'child_process'
import { promisify } from 'util'

import { repoFromPrUrl } from '../electron/main/mr_repos.js'

const execFileAsync = promisify(execFile)
const REPO = 'G-Eskayo/marvin'
const repoOf = (prUrl) => repoFromPrUrl(prUrl) || REPO
const REENGAGEMENT_LABEL = 'needs-reengagement'

function assertGithubPrUrl(prUrl) {
  if (typeof prUrl !== 'string' || !prUrl.startsWith('https://github.com/')) {
    throw new Error(`Not a GitHub PR URL: ${prUrl}`)
  }
}

function assertPrNumber(number) {
  if (!Number.isInteger(number) || number <= 0) {
    throw new Error(`Invalid PR number: ${number}`)
  }
}

async function sendFeedback({ prUrl, ticketNumber, reasons, comment }, exec = execFileAsync) {
  assertGithubPrUrl(prUrl)
  const repo = repoOf(prUrl)
  const lines = ['Reverted by dashboard review.']
  if (reasons && reasons.length > 0) {
    lines.push('', 'Reasons:', ...reasons.map((r) => `- ${r}`))
  }
  if (comment && comment.trim()) {
    lines.push('', comment.trim())
  }
  const feedback = lines.join('\n')
  await exec('gh', ['pr', 'comment', prUrl, '--body', feedback])
  if (ticketNumber) {
    await exec('gh', ['issue', 'comment', String(ticketNumber), '--repo', repo, '--body', feedback])
  }
}

export async function handleRevertRequest({ action, number, repo, reason, dryRun }, exec = execFileAsync) {
  if (action !== 'preview' && action !== 'execute') {
    return {
      status: 400,
      body: { status: 'error', error: `Unknown revert action: ${action}` }
    }
  }

  try {
    assertPrNumber(number)
    if (typeof repo !== 'string' || !repo.includes('/')) {
      throw new Error('Invalid repo format')
    }

    const python = `${process.env.HOME}/.agents/venv/bin/python`
    const script = `${process.env.HOME}/.agents/lib/auto_merge_executor.py`
    const args = ['revert', action === 'preview' ? '--dry-run' : '--no-dry-run', String(number), repo, reason || 'manual revert']

    // For now, run the executor locally; in production this shells to auto_merge_executor.py revert
    const { stdout, stderr } = await exec(python, [script, ...args], { timeout: 60_000, maxBuffer: 10 * 1024 * 1024 })
    const result = JSON.parse(stdout)

    if (result.status === 'error') {
      return {
        status: result.status === 'conflict' ? 409 : 500,
        body: result
      }
    }

    if (action === 'preview') {
      return {
        status: 200,
        body: { status: 'preview', dependents: result.dependents || [], ticket: result.ticket || null }
      }
    }

    // Execute the revert: send feedback if PR was reverted
    if (result.status === 'reverted' && result.url) {
      const prUrl = result.url
      const ticketNumber = result.ticket
      try {
        await sendFeedback({ prUrl, ticketNumber, reasons: ['auto-merged PR reverted'], comment: reason }, exec)
      } catch (err) {
        // Log but don't fail the whole operation
        console.error(`Failed to send feedback on reverted PR: ${err.message}`)
      }
    }

    return {
      status: 200,
      body: result
    }
  } catch (err) {
    return {
      status: 500,
      body: { status: 'error', error: String(err.message || err) },
      error: `Revert failed: ${err?.stack || err}`
    }
  }
}
