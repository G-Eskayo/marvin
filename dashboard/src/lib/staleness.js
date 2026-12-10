// How long a check is trusted at full color before it starts visually
// greying out (ADR 0033's Staleness gradient term). All v1 checks run in
// one sweep every 15 minutes (see com.marvin.health-check), so one shared
// tolerance is honest about what this build actually does -- true
// per-check tolerance (a daily check staying "fresh" far longer than a
// storm-detection check) is a real extension for whenever checks start
// running on genuinely different schedules, not simulated here.
export const STALE_AFTER_MS = 30 * 60 * 1000

export function stalenessOpacity(checkedAt, now = Date.now()) {
  if (!checkedAt) return 0.35 // never checked at all -- near-fully grey
  const checkedMs = new Date(checkedAt).getTime()
  if (!Number.isFinite(checkedMs)) return 0.35 // invalid date
  const ageMs = now - checkedMs
  if (ageMs <= STALE_AFTER_MS) return 1
  // Linear fade from full color at STALE_AFTER_MS to mostly-grey by 4x that.
  const fadeRange = STALE_AFTER_MS * 3
  const fraction = Math.min(1, (ageMs - STALE_AFTER_MS) / fadeRange)
  return 1 - fraction * 0.65
}
