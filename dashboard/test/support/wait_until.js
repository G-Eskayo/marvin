/**
 * wait_until — shared polling utility for tests (marvin#1710).
 *
 * Loop-then-final-recheck semantics: check the condition periodically within the timeout,
 * then do one final check at the deadline. Matches Python's wait_until pattern.
 */

export async function waitUntil(cond, { timeout = 3000, interval = 20 } = {}) {
  const end = Date.now() + timeout
  while (!cond() && Date.now() < end) {
    await new Promise((r) => setTimeout(r, interval))
  }
  // Final recheck at the deadline
  return cond()
}
