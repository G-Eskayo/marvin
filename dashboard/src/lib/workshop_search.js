// Search Workshop items by literal substring match against a per-item haystack (#1202).
// Cache uses a WeakMap so items are GCed naturally when no longer referenced.

const haystackCache = new WeakMap()

function buildHaystack(item) {
  const parts = []
  parts.push(`#${item.number}`)
  if (item.project) parts.push(`project#${item.number}`, item.project)
  if (item.repo) {
    const repoShort = item.repo.split('/')[1]
    if (repoShort) parts.push(`${repoShort}#${item.number}`)
  }
  if (item.title) parts.push(item.title)
  if (Array.isArray(item.labels)) parts.push(...item.labels)
  if (item.project) parts.push(item.project)
  return parts.join(' ').toLowerCase()
}

export function searchWorkshop(query, items) {
  if (!query || typeof query !== 'string') return null
  const trimmed = query.trim().toLowerCase()
  if (!trimmed) return null
  if (!Array.isArray(items)) return null

  return items.filter((item) => {
    if (!item) return false
    let haystack = haystackCache.get(item)
    if (!haystack) {
      haystack = buildHaystack(item)
      haystackCache.set(item, haystack)
    }
    return haystack.includes(trimmed)
  })
}
