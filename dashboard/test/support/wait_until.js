/**
 * Shared test support: synchronization helpers for dashboard tests.
 */

/**
 * Block until cond() returns truthy or timeout elapses.
 *
 * Returns a promise that resolves to true if cond became truthy before timeout,
 * false otherwise. Uses Date.now() for timing.
 *
 * @param {Function} cond - A function that returns truthy when the condition is met
 * @param {Object} options - Configuration options
 * @param {number} options.timeout - Timeout in milliseconds (default: 3000)
 * @param {number} options.interval - Poll interval in milliseconds (default: 20)
 * @returns {Promise<boolean>} true if condition met, false if timeout
 */
export async function waitUntil(cond, { timeout = 3000, interval = 20 } = {}) {
  const end = Date.now() + timeout
  while (true) {
    if (cond()) return true
    if (Date.now() >= end) return false
    await new Promise((r) => setTimeout(r, interval))
  }
}
