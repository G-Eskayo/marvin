export function shouldAutoRestart(status, demoHold, lastInteractionAt, now = Date.now()) {
  if (!status?.staged || demoHold) {
    return false
  }
  const tenMinutesMs = 10 * 60 * 1000
  if (!lastInteractionAt) {
    return false
  }
  return now - lastInteractionAt > tenMinutesMs
}

export function shaToast(sha) {
  if (!sha || sha === 'unknown') {
    return 'Build SHA: unknown'
  }
  return `Build SHA: ${sha}`
}

export function applyUpdateTrigger(status) {
  if (!status?.staged) {
    return { show: false }
  }
  return {
    show: true,
    sha: status.sha,
    stagedAt: status.stagedAt
  }
}
