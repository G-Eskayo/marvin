// What a PR card should SAY and which buttons it should offer, decided once.
//
// MR Review used to render one paragraph per condition, so a single PR could show six messages at once, some
// contradicting each other ("nothing to approve" beside "approve once checks finish", 2026-10-06). Now the
// conditions are ranked and the first one that applies is the whole story: one headline, one explanation, and
// only the buttons that make sense. A button that cannot be used is hidden, not left looking clickable; the
// exception is a PR that is only WAITING (checks running, decisions to answer), where a disabled Approve tells
// you it is coming. Order is the merge queue's (marvin#231): a stacked PR can be approved, and waits in the queue.

// Codes the function re-derives live above this point. If one of these is left over from an earlier click,
// it is stale as soon as the state changes, so it is never shown as an error.
const MIRRORED_REFUSALS = /^(SENT_BACK|CI_PENDING|CI_FAILED|WRONG_BASE|NO_UI_EVIDENCE|IMAGES_UNPINNED|DECISIONS_PENDING|DECISIONS_UNSTRUCTURED)\b/

// The owner's answer on #767 (marvin#848): a draft offers no Approve until it's marked ready for review. A merge
// already under way (merging, saved, merged) is shown as it is.
const DRAFT_KEEPS = new Set(['merging', 'queued', 'merged'])

export function describePrState(pr, opts = {}) {
  const view = describeState(pr, opts)
  if (!pr.isDraft || DRAFT_KEEPS.has(view.kind)) return view
  // A draft with mock-ups and ready underlying state: approve the look (start the build)
  // Note: approved-look label is on the ticket, not the PR, so read from opts.ticketLabels (if provided)
  const ticketLabels = opts.ticketLabels || []
  if (view.kind === 'ready' && pr.mockups?.length && !ticketLabels.includes('approved-look')) {
    return { ...view, kind: 'draft-mockup', tone: 'ready', headline: 'Approve the look?', detail: 'The design looks good here? Approve to start the build.', approve: 'enabled', note: null }
  }
  if (view.kind === 'ready') {
    return { ...view, kind: 'draft', tone: 'wait', headline: 'Draft', detail: 'Approve shows once it is marked ready for review on GitHub.', approve: 'hidden', note: null }
  }
  return view.approve === 'hidden' ? view : { ...view, approve: 'hidden' }
}

function describeState(pr, { status = 'idle', errorMessage = null, progress = false, machine = null } = {}) {
  const ci = pr.checks || { state: 'none', failing: [], pending: [] }
  const base = (kind, tone, headline, detail, approve, deny, extra = {}) => ({ kind, tone, headline, detail, approve, deny, actions: [], note: null, rework: null, checkProgress: false, ...extra })
  const main = pr.baseProblem?.expected || 'main'
  // Each check's own row is known (marvin#555): the card can show the progress bar and per-check drill-down.
  const hasRuns = Array.isArray(ci.runs) && ci.runs.length > 0

  if (status === 'approving') {
    // With the stage-by-stage view (marvin#568) the bar shows what is happening; the sentence only says it carries on.
    // marvin#762: a merge that failed over to this Mac says so first, in the owner's words ("The Mac mini is offline…").
    const said = errorMessage ? `${errorMessage} ` : ''
    return base('merging', 'working', 'Merging…', said + (progress
      ? 'You can leave this screen; it carries on.'
      : 'Merging. It is rebased and retested first only if main changed files this PR also changes. You can leave this screen; it carries on.'), 'hidden', 'hidden')
  }

  // marvin#762: no Mac could take the approval. It is saved and merges by itself when one comes back, so Approve is
  // not offered again; Deny still is (it cancels the saved approval).
  if (status === 'queued') {
    return base('queued', 'working', 'Approved: waiting for a Mac to merge it', errorMessage || 'No Mac can merge right now. Your approval is saved and will merge by itself when one comes back.', 'hidden', 'enabled')
  }

  // marvin#940: the merge machine refused it for memory and queued it; it merges there by itself when pressure drops.
  // The owner's words for the headline (2026-10-30); the detail is that machine's own message.
  if (status === 'waiting-memory') {
    return base('queued', 'working', `Approved: waiting for memory on the ${machine || 'Mac mini'}`, errorMessage || 'It merges by itself when memory pressure drops.', 'hidden', 'enabled')
  }

  if (status === 'merged') {
    // marvin#940: merged on a backup Mac (the Mini was short of memory): say which, and flag another OS.
    if (machine) return base('merged', 'ready', 'Merged', `Merged on ${machine}.${errorMessage ? ` ${errorMessage}` : ''}`, 'hidden', 'hidden')
    return errorMessage
      ? base('merged', 'ready', 'Merged on GitHub', 'It was merged on GitHub by hand while the dashboard was merging it, so the dashboard stopped following its merge.', 'hidden', 'hidden')
      : base('merged', 'ready', 'Merged', null, 'hidden', 'hidden')
  }

  // The webhook restarted (or went away) mid-merge (marvin#568): said at once, and Approve again is offered.
  if (status === 'interrupted') {
    return base('interrupted', 'blocked', 'The merge was interrupted', errorMessage || 'The merge was interrupted when the webhook restarted. Approve again.', 'enabled', 'enabled')
  }

  // Sent back because it was asking without options (ticketless PRs get the label; ticketed ones go through deny/reengagement)
  if (pr.labels?.includes('sent-back-for-options')) {
    return base('sent-back-for-options', 'blocked', 'Waiting for options',
      'This PR was sent back because it asked you to choose without giving you options. ' +
      'Once the author restates the questions as a Decisions section (docs/agents/decisions-format.md in marvin), ' +
      'you will see buttons to pick from here.',
      'hidden', 'hidden')
  }

  if (pr.sentBack) {
    if (pr.rework?.state === 'held') {
      return base('sent-back', 'blocked', 'On hold: this feedback waits for a person',
        pr.rework.detail || 'The ticket is on hold. The pipeline will not rebuild it until the hold is lifted.',
        'hidden', 'hidden',
        { rework: pr.rework || null })
    }
    return base('sent-back', 'blocked', 'Sent back for rework',
      "This PR's ticket was rejected, and a reworked version will update this same PR, so there is nothing to approve.",
      'hidden', 'hidden',
      { rework: pr.rework || null, actions: [{ id: 'clearSentBack', label: 'The rework is already in? Clear the sent-back label' }] })
  }

  // Its ticket is closed: the work landed another way (built directly, or by another PR), so this one is probably a
  // duplicate (#319, 2026-10-09). Close it on GitHub once main is confirmed to have the change.
  if (pr.ticketClosed) {
    return base('ticket-closed', 'blocked', 'Its ticket is already closed',
      `Ticket ${pr.ticketRef ? `#${pr.ticketRef} ` : ''}was closed, so this PR is probably superseded: the work reached ${main} another way. Check that ${main} has it, then close this PR on GitHub.`,
      'hidden', 'enabled')
  }

  if (status === 'reengaged') {
    return base('sent-back-now', 'blocked', 'Not merged: sent back for rework',
      `${errorMessage || 'The merge gate rejected it.'} The ticket will be rebuilt and this PR updated.`, 'hidden', 'hidden')
  }

  // marvin#231: approved and in the merge queue on the merge Mac (one queue for both Macs and the phone). It merges by
  // itself in its turn; the line under the title says where it is or what it waits for. Deny still takes it out.
  // A merge that just failed here says so (its failed stage on the strip), even while the list still shows it queued.
  const mq = status === 'error' ? null : pr.mergeQueue
  if (mq?.state === 'running') {
    return base('merging', 'working', 'Merging…', 'You can leave this screen; it carries on.', 'hidden', 'hidden')
  }
  if (mq?.queued) {
    return base('in-queue', 'working', 'Approved: in the merge queue', null, 'hidden', 'enabled')
  }

  // What the post-merge rebase found (#225): {state: clean | conflict | tests_failed | error, after, files}.
  const rb = pr.rebase || null

  if (pr.conflicts) {
    const since = rb?.state === 'conflict' && rb.files?.length ? `Since #${rb.after} merged it conflicts in ${rb.files.join(', ')}. ` : ''
    return base('conflict', 'blocked', `Conflicts with ${main}`,
      `${since}It can't merge as it is. The hourly scan first tries to resolve it automatically (when both sides only added lines); a real conflict sends a pipeline PR's ticket back to be rebuilt on the current ${main}, and flags a hand-made PR for you.`, 'hidden', 'hidden')
  }

  if (ci.state === 'failing') {
    return base('checks-failed', 'blocked', 'GitHub checks failed',
      `${ci.failing.join(', ')}. It is sent back for rework automatically, so there is nothing to approve.`, 'hidden', 'hidden',
      { checkProgress: hasRuns })
  }

  // Captioned-image fallback: PR offers Option A, B, C... without a Decisions section. Owner picks one, dashboard
  // synthesizes the Decisions block, and merge unlocks.
  if (pr.labelledOptions?.length) {
    const opts = pr.labelledOptions.map(o => o.letter).join(', ')
    return base('labelled-options', 'wait', 'Answer the labeled options',
      `The PR offers options as captioned images (${opts}). Pick your choice below and Approve becomes available once answered.`,
      'disabled', 'enabled',
      { actions: [{ id: 'answerLabelledOptions', label: 'Answer the labeled options' }] })
  }

  // The owner's hard rule (marvin #374): a change to how the app looks is approved only with images to look at.
  if (pr.needsImages) {
    const files = pr.needsImages.files || []
    const shown = files.slice(0, 3).join(', ') + (files.length > 3 ? ` and ${files.length - 3} more` : '')
    if (pr.needsImages.unpinned?.length) {
      return base('needs-images', 'blocked', 'Needs images',
        `It changes how the app looks${shown ? ` (${shown})` : ''}, but its screenshots aren't pinned to a commit, so you may be seeing old copies. ` +
          'Link them by the commit they were taken at, and Approve appears here.', 'hidden', 'enabled')
    }
    return base('needs-images', 'blocked', 'Needs images',
      `It changes how the app looks${shown ? ` (${shown})` : ''} but its description shows no screenshots. ` +
        'Add images of the changed screens to the PR, and Approve appears here.', 'hidden', 'enabled')
  }

  // The owner's rule (2026-10-09): if a PR asks him to choose, it gives him options to answer, and it can't be approved
  // until the required ones are answered. Asking in prose, or a broken Decisions section, is too vague to approve.
  const dec = pr.decisions
  if (pr.vague || dec?.problems?.length) {
    const why = pr.vague ? pr.vague.reasons[0] : dec.problems[0]
    return base('needs-options', 'blocked', 'Too vague: needs options',
      `It asks you to choose something but gives you no way to answer (${why}). Send it back so the author lists the ` +
        'choices as a Decisions section; then you pick from buttons here.', 'hidden', 'enabled',
      { actions: [{ id: 'sendBackForOptions', label: 'Send back for options' }] })
  }
  if (dec?.pending?.length) {
    const n = dec.pending.length
    return base('decisions-pending', 'wait', 'Answer the decisions first',
      `${n} decision${n === 1 ? '' : 's'} still open (${dec.pending.join(', ')}). Pick your answers in the Decisions section ` +
        'and submit; Approve becomes available once every required one is answered.', 'disabled', 'enabled')
  }

  if (pr.baseProblem?.parent) {
    // Stacked on another open PR: it waits for that one, and is moved onto main automatically when it merges.
    const b = pr.baseProblem
    const parent = `#${b.parent.number}${b.parent.title ? ` ${b.parent.title}` : ''}`
    // marvin#231: Approve queues it; the queue merges ${parent} first, then moves this one onto main and retests it.
    return base('stacked', 'wait', `Stacked on ${parent}`,
      `It builds on #${b.parent.number}. Approving queues it: it merges after #${b.parent.number}, moved onto ${b.expected}, rebased and retested.`,
      'enabled', 'enabled')
  }

  if (pr.baseProblem) {
    const b = pr.baseProblem
    return base('wrong-base', 'blocked', `Targets ${b.base}, not ${b.expected}`,
      `Merging it here would not put the work on ${b.expected}. ` +
        (b.parent ? `It is stacked on #${b.parent.number}: merge that first, then change this PR's base to ${b.expected}.` : `Change its base to ${b.expected} on GitHub first.`),
      'hidden', 'enabled')
  }

  // An older PR changing the same files no longer holds this one (marvin#231): Approve queues it, and the queue rebases
  // and retests it on the main of its turn; a conflict then goes to the resolver.

  if (ci.state === 'pending') {
    // Gil, 2026-10-21: with each check known, the progress view (N of M done, what's running, last checked) replaces
    // the sentence. Without the rows (older data), the sentence stays.
    return base('waiting-checks', 'wait', 'Waiting for GitHub checks',
      hasRuns ? null : `${ci.pending.join(', ')} still running. Approve becomes available when they finish.`, 'disabled', 'enabled',
      { checkProgress: hasRuns })
  }

  if (status === 'error' && /^GITHUB_OUTAGE\b/.test(errorMessage || '')) {
    return base('github-outage', 'wait', 'GitHub is having an outage',
      'The last merge attempt hit a GitHub server error (githubstatus.com). Nothing is wrong with this PR and it was not sent back. Approve again once GitHub recovers.', 'enabled', 'enabled')
  }

  // IMAGES_STALE cannot be re-verified live: it needs the gate's `gh api compare` to check whether
  // UI files changed after the pinned commit. The user can re-pin images in the PR body without pushing,
  // so Approve stays enabled to allow a retry (like GITHUB_OUTAGE above).
  if (status === 'error' && /^IMAGES_STALE\b/.test(errorMessage || '')) {
    return base('images-stale', 'blocked', 'Images are older than the latest change', errorMessage, 'enabled', 'enabled')
  }

  if (status === 'error' && errorMessage && !MIRRORED_REFUSALS.test(errorMessage)) {
    return base('error', 'blocked', 'The last merge attempt failed', errorMessage, 'enabled', 'enabled')
  }

  if (rb?.state === 'tests_failed') {
    return base('tests-after-rebase', 'wait', 'Tests fail on the latest main',
      `After #${rb.after} merged, this PR's tests fail once it is rebased onto ${main}. Approve runs them again and sends it back if they still fail.`, 'enabled', 'enabled')
  }

  // Auto-merge's shadow verdict (ADR 0064, #341): what it WOULD do, shown while Gil keeps approving.
  const am = pr.autoMerge
  const amNote = !am ? null : am.verdict === 'auto'
    ? `Auto-merge (shadow): would merge${am.score != null ? ` (tests caught ${am.score}% of planted bugs)` : ''}`
    : `Auto-merge (shadow): would wait for you: ${(am.reasons || [])[0] || 'see the rules'}`
  const notes = [ci.state === 'passing' ? 'GitHub checks passed' : null, rb?.state === 'clean' ? `still merges cleanly onto ${main} after #${rb.after} merged` : null, amNote].filter(Boolean)
  return base('ready', 'ready', 'Ready to merge', null, 'enabled', 'enabled', { note: notes.length ? notes.join(' · ') : null })
}

// marvin#231, owner decision on PR #987 ("Hide the line"): the queue line is not shown when the card's headline already
// says the same thing ("checks failing: …" beside "GitHub checks failed"). Keyed by the card's kind; a queued card
// always keeps its line, since only the line says its place.
const SAID_BY_HEADLINE = {
  'checks-failed': /^checks failing\b/,
  'decisions-pending': /\bDecisions? (?:is|are) waiting for you$/,
  'needs-options': /^asks you to choose without options$/,
  conflict: /^conflicts with\b/,
  'sent-back': /^sent back for rework$/,
  stacked: /^waits for #\d+ \(it's built on it\)$/,
  'wrong-base': /^targets\b/,
  merging: /^merging now$/
}
export function queueLineFor(pr, opts = {}) {
  const entry = pr?.mergeQueue
  if (!entry?.reason) return null
  const kind = describePrState(pr, opts).kind
  return SAID_BY_HEADLINE[kind]?.test(entry.reason) ? null : entry
}
