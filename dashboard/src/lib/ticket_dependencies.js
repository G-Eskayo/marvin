// Dependencies come from either inline "Blocked by #n" or the to-issues
// template's "## Blocked by" section (bullets of #n refs, or "None ...").
export function dependencyRefs(issue) {
  const body = issue.body || ''
  const refs = []
  for (const m of body.matchAll(/\bBlocked by\s+(?:[\w.-]+\/[\w.-]+)?#(\d+)/gi)) refs.push(Number(m[1]))
  const sec = body.match(/##\s*Blocked by\s*\n([\s\S]*?)(?=\n##\s|$)/i)
  if (sec) for (const m of sec[1].matchAll(/#(\d+)/g)) refs.push(Number(m[1]))
  return [...new Set(refs)]
}

// A ticket that is on hold, or was closed as not planned, will not be finished soon (or ever), so waiting on
// it would park the dependent forever. Those are not blockers; the dependent's card says it is ignoring them.
export function openDependencies(issue, openNumbers, ignored = new Set()) {
  return dependencyRefs(issue).filter((n) => openNumbers.has(n) && !ignored.has(n))
}
