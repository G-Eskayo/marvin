// Workshop search (#1202): filter the Now feed by ticket/PR number, title, labels, or project.
// Pure functions — no React, no IPC. Reuses the flat item list buildNow already produces.

// Normalize a search query: empty/whitespace → null (inactive query), else trimmed lowercase.
export function normalizeQuery(input) {
  if (!input || typeof input !== 'string') return null
  const trimmed = input.trim()
  return trimmed.length > 0 ? trimmed.toLowerCase() : null
}

// Parse a number-based query: bare digits or prefix#digits. Anchored patterns prevent greedy splits.
function parseNumberQuery(query) {
  const bareNumber = /^\d+$/.exec(query)
  if (bareNumber) return { type: 'bare', number: Number(bareNumber[0]) }

  const withHash = /^(.*?)#(\d+)$/.exec(query)
  if (withHash) {
    const [, prefix, number] = withHash
    return { type: 'prefixed', prefix: prefix.toLowerCase(), number: Number(number) }
  }

  return null
}

// Match one item against the parsed query. Return true if it matches.
function matchesWorkshopItem(item, query) {
  if (!query || !item) return false

  const numberParse = parseNumberQuery(query)
  if (numberParse) {
    if (numberParse.type === 'bare') {
      // Bare number matches PR #N, ticket #N only. Not a substring match.
      if (item.number === numberParse.number) return true
      // No fallthrough for substring matching when a bare number is provided.
      return false
    } else if (numberParse.type === 'prefixed') {
      // prefix#number: match the repo (last segment or catalog id) + number.
      // Empty prefix matches any item with the number.
      if (item.number === numberParse.number) {
        if (numberParse.prefix === '') {
          // #number with no prefix matches any number
          return true
        }
        // prefix#number: must match the repo or catalog id
        const repo = item.repo ? String(item.repo).split('/').pop().toLowerCase() : ''
        const catalogId = (item.project || '').toLowerCase()
        const prefix = numberParse.prefix
        if (repo === prefix || catalogId === prefix) {
          return true
        }
      }
      // No fallthrough for substring matching when a prefixed number is provided.
      return false
    }
  }

  // Case-insensitive substring match in title, labels, project (only if not a number query).
  const title = (item.title || '').toLowerCase()
  if (title.includes(query)) return true

  const labels = Array.isArray(item.ticket?.labels) ? item.ticket.labels : []
  for (const label of labels) {
    if (String(label).toLowerCase().includes(query)) return true
  }

  const project = (item.project || '').toLowerCase()
  if (project.includes(query)) return true

  return false
}

// Filter items by query. Return filtered items or null if query is inactive.
export function searchWorkshop(query, items) {
  const normalized = normalizeQuery(query)
  if (normalized === null) return null

  const filtered = []
  for (const item of items || []) {
    if (matchesWorkshopItem(item, normalized)) {
      filtered.push(item)
    }
  }
  return filtered
}

export { matchesWorkshopItem }
