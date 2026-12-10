// Polling utility: waitUntil(cond, { timeout = 5000, interval = 50 }).
// Shared replacement for inline polling loops in test files. Same style as temp_home.js.

export async function waitUntil(cond, { timeout = 5000, interval = 50 } = {}) {
  const start = Date.now()
  while (true) {
    try {
      const result = await cond()
      if (result) return true
    } catch (e) {
      // Condition threw; propagate immediately (like Python wait_until)
      throw e
    }
    if (Date.now() - start >= timeout) return false
    await new Promise(r => setTimeout(r, Math.min(interval, timeout - (Date.now() - start))))
  }
}
