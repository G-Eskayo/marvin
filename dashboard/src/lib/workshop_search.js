// Workshop search: match items by number (repo#N) or text in title (#862). Every match succeeds if the item is in a
// matching section (or all sections if none match); sections with zero matches are hidden during search.
// This is for navigation—finding "who needs what"—not cross-match (AND semantics): a query matching both a number
// and a word should match items where either condition holds separately per item.

// Match a number shape: "12", "app#123", "acme/app#5" — anything that ends with # and digits.
const NUMBER_RE = /(?:^|#)(\d+)$/
// A single word: "search" or "build" (case-insensitive). Matches are substring matches so "build" finds "rebuilding".
const textOf = (item) => `${item.title} ${item.number}`.toLowerCase()

// Extract number match from query (e.g. if query is "123", extract 123; if "app#123", extract 123).
// Returns { type: 'number', value: num } or null if no number pattern found.
export function numberMatches(query) {
  const m = NUMBER_RE.exec(query)
  if (!m) return null
  const num = parseInt(m[1], 10)
  return { type: 'number', value: num }
}

// All the item keys and covered keys to check: an item's own number and any it covers (closed tickets, etc).
export function itemNumbers(item) {
  const nums = [item.number]
  if (item.type === 'pr' && item.ticketNumber != null) nums.push(item.ticketNumber)
  if (item.covers?.length) {
    for (const key of item.covers) {
      const m = NUMBER_RE.exec(key)
      if (m) nums.push(parseInt(m[1], 10))
    }
  }
  return nums
}

// Search a list of items. Query can match by:
// - number (e.g. "123" or "app#456" or "acme/app#789"): any item whose number, ticket number, or covered key matches
// - text (e.g. "search"): any item whose title contains the word (case-insensitive, substring match)
// A query that looks like both (e.g. "build 123") tries both; an item matches if either condition succeeds.
// Search excludes waiting items (they're not part of the Now view's focus on "your move").
// Returns { matches: Set<item.key>, sections: Set<section> } — the item keys that matched and which sections they are in.
export function searchWorkshop(query, items) {
  if (!query || !query.trim()) return { matches: new Set(), sections: new Set() }

  const q = query.trim().toLowerCase()
  const matches = new Set()
  const sections = new Set()

  // Try to find a number match in the query
  const numMatch = numberMatches(q)
  const hasNumberPart = !!numMatch || /\d/.test(q)

  for (const item of items) {
    // Skip waiting items — they're not part of the Now view's "your move" focus
    if (item.step?.section === 'waiting') continue

    let isMatch = false

    // Check number match
    if (numMatch) {
      const nums = itemNumbers(item)
      if (nums.includes(numMatch.value)) isMatch = true
    }

    // Check text match (always try substring match)
    if (!isMatch && textOf(item).includes(q)) isMatch = true

    if (isMatch) {
      matches.add(item.key)
      if (item.step?.section) sections.add(item.step.section)
    }
  }

  return { matches, sections }
}
