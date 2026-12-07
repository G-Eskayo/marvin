import { openDependencies } from './ticket_dependencies.js'

// Build a reverse-adjacency (blocks) graph for one repo, excluding held/not-planned
export function blocksGraph(tickets, repo) {
  const graph = {}
  const openNumbers = new Set()
  const heldNumbers = new Set()
  const notPlannedNumbers = new Set()

  // First pass: collect open numbers and special sets
  for (const t of tickets) {
    const isOpen = t.state === 'OPEN'
    if (isOpen) openNumbers.add(t.number)
    const labels = new Set((t.labels || []).map((l) => l.name || l))
    if (labels.has('hold')) heldNumbers.add(t.number)
    if (t.state === 'CLOSED' && t.stateReason === 'NOT_PLANNED') notPlannedNumbers.add(t.number)
  }

  const ignored = new Set([...heldNumbers, ...notPlannedNumbers])

  // Build reverse edges
  for (const t of tickets) {
    if (!openNumbers.has(t.number)) continue
    const deps = openDependencies(t, openNumbers, ignored)
    for (const dep of deps) {
      if (!graph[dep]) graph[dep] = []
      graph[dep].push(t.number)
    }
  }

  return graph
}

// BFS to find all tickets transitively unblocked by a given ticket.
// Pass ticketMap for O(1) lookup; if passed an array, still works but is slower.
export function transitiveUnblocks(number, repo, graph, ticketsOrMap) {
  const visited = new Set([number]) // Mark starting node as visited
  const queue = [number]
  const items = []

  // Support both Map and array for backwards compatibility
  let ticketMap = ticketsOrMap
  if (ticketsOrMap && !ticketsOrMap.get) {
    // It's an array, convert to Map
    ticketMap = new Map(ticketsOrMap.map((t) => [t.number, t]))
  }

  while (queue.length > 0) {
    const current = queue.shift()
    const dependents = graph[current] || []
    for (const dep of dependents) {
      if (!visited.has(dep)) {
        visited.add(dep) // Mark as visited at enqueue time to prevent duplicates in diamond graphs
        queue.push(dep)
        if (ticketMap) {
          const ticket = ticketMap.get(dep)
          if (ticket) {
            items.push({ repo: ticket.repo, number: dep, title: ticket.title })
          }
        }
      }
    }
  }

  items.sort((a, b) => a.number - b.number)

  return {
    count: items.length,
    items: items.slice(0, 3) // Top 3 only
  }
}
