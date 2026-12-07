// Stuck items classifier (called by lib/stuck_sweep.py): reads dashboard facts (tickets, PRs, events, queue, running)
// on stdin, invokes buildNow() and ticketStep/prStep from next_step.js, outputs the stuck section with classification
// context (original reason, mergeQueue data) as JSON for Python to sub-classify.
import { buildNow, ticketStep, prStep } from './next_step.js'

let body = ''
process.stdin.setEncoding('utf8')
process.stdin.on('data', (chunk) => { body += chunk })
process.stdin.on('end', () => {
  try {
    const sources = JSON.parse(body)
    const now = sources.now ? new Date(sources.now).getTime() : Date.now()
    // Convert events object to Map if needed (from JSON it comes as object)
    if (sources.events && !(sources.events instanceof Map)) {
      sources.events = new Map(Object.entries(sources.events))
    }
    const { sections } = buildNow(sources, now)
    const stuck = sections.stuck || []
    // Each item with the step and original context (reason, mergeQueue) for Python's sub-classifier
    const output = stuck.map((item) => ({
      type: item.type,
      repo: item.repo,
      number: item.number,
      title: item.title,
      key: item.key,
      verb: item.step.verb,
      stuckSince: item.step.stuckSince,
      worker: item.worker,
      // Original ticket/PR data for context
      reason: item.ticket?.reason || null,
      mergeQueue: item.pr?.mergeQueue || null,
      checks: item.pr?.checks || null,
      conflicts: item.pr?.conflicts || false,
    }))
    process.stdout.write(JSON.stringify(output) + '\n')
  } catch (err) {
    process.stderr.write(`stuck_cli error: ${err.message}\n`)
    process.exit(1)
  }
})
