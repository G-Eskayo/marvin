// Approve on a draft mock-up PR (marvin#729): it starts the build of the approved look on the same PR instead of
// merging. Kept out of index.js so the tests run this code itself (#1666 review), with exec and the scan injected.

import { addLabelOrCreate } from './gh_label.js'

const MARKER = /<!--\s*marvin:mockup\s+([^\s>]+)\s*-->/gi   // the same detection as mr_review.js
const DESIGN_PAGE = /^docs\/design\/(?:.+\/)?index\.html$/
const withoutCode = (body) => String(body || '')
  .replace(/^\s*(```|~~~)[\s\S]*?^\s*\1[^\n]*$/gm, '')
  .replace(/`[^`\n]*`/g, '')

// { mockup: true } a draft with mock-ups (start the build), { mockup: false } anything else (merge as usual), or
// { refuse: {status, body} } when GitHub can't say: never merge a PR that might be an unfinished design draft.
export async function draftMockupCheck (prUrl, exec) {
  let pr
  try {
    const out = await exec('gh', ['pr', 'view', prUrl, '--json', 'isDraft,body,files'])
    pr = JSON.parse(out.stdout)
  } catch (e) {
    return { refuse: { status: 503, body: { merged: false, error: `Could not verify draft status: ${e.message}`, dependency_failure: true } } }
  }
  if (!pr?.isDraft) return { mockup: false }
  const marked = [...withoutCode(pr.body).matchAll(MARKER)].length > 0
  const hasDesignPage = Array.isArray(pr.files) && pr.files.some((f) => DESIGN_PAGE.test(f?.path || ''))
  const onlyDesignFiles = pr.files?.length > 0 && pr.files.every((f) => /^docs\/design\//.test(f?.path || ''))
  return { mockup: marked || (hasDesignPage && onlyDesignFiles) }
}

// Label the ticket approved-look (in its own repo), comment once, start a scan. Approving twice does nothing more.
export async function handleDraftMockupApproval (prUrl, approvedBy, reply, { exec, trigger = () => {} }) {
  try {
    const match = prUrl.match(/github\.com\/([\w.-]+\/[\w.-]+)\/pull\/(\d+)/)
    if (!match) { reply.result(400, { merged: false, error: 'Could not parse PR URL' }); return }
    const [, repo, prNumber] = match
    const pr = JSON.parse((await exec('gh', ['pr', 'view', prNumber, '--repo', repo, '--json', 'body,isDraft'])).stdout)
    if (!pr.isDraft) { reply.result(400, { merged: false, error: 'PR is not a draft' }); return }
    const ticketMatch = String(pr.body || '').match(/(?:Closes|Part of)\s+((?:[\w.-]+\/[\w.-]+)?#(\d+))/)
    if (!ticketMatch) { reply.result(400, { merged: false, error: 'Could not find ticket number in PR' }); return }
    const ticketNumber = ticketMatch[2]
    const ticketRepo = ticketMatch[1].match(/^([\w.-]+\/[\w.-]+)#/)?.[1] || repo
    let needsLabel = false
    try {
      const labels = JSON.parse((await exec('gh', ['issue', 'view', ticketNumber, '--repo', ticketRepo, '--json', 'labels'])).stdout).labels || []
      needsLabel = !labels.some((l) => l.name.toLowerCase() === 'approved-look')
      if (needsLabel) {
        await addLabelOrCreate(exec, ['issue', 'edit', ticketNumber, '--repo', ticketRepo], 'approved-look')
      }
    } catch (error) {
      error.labelled = true
      error.message = `Couldn't label the ticket: ${error.message}`
      throw error
    }
    if (needsLabel) {
      await exec('gh', ['pr', 'comment', prNumber, '--repo', repo, '--body', 'The look is approved! Starting the build…'])
      try { await trigger() } catch { /* best effort: the scan runs on its own schedule */ }
    }
    reply.result(200, { buildStarted: true, ticket: ticketNumber, message: 'Approved design build started' })
  } catch (error) {
    console.error('[draft-mockup-approval] error:', error.message)
    const message = error.labelled ? error.message : `Failed to process approved-look: ${error.message}`
    reply.result(500, { merged: false, error: message })
  }
}
