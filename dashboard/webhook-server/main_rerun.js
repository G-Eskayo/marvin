// Main CI re-run logic: on attempt 1 fail, request GitHub to re-run; on attempt 2+, track deadline.
// Mirrors fetchMainCiStatus and related functions in merge_facts.js (marvin#1658).

export async function fetchMainRunStatus(exec, repo, headSha, { timeout = 30_000 } = {}) {
  if (!headSha) throw new Error("main's head commit is unknown")
  // Fetch the live run on the main branch's head commit
  const { stdout } = await exec('gh', ['api', 'repos', repo, 'commits', headSha, '--jq', '{run_id: .check_runs[-1].run_id, status: .check_runs[-1].status, attempt: .check_runs[-1].run_attempt}'], { timeout })
  const lines = String(stdout || '').trim().split('\n')
  const data = lines.map((l) => { try { return JSON.parse(l) } catch { return null } }).filter(Boolean)
  return data[0] || { status: 'unknown', attempt: null, run_id: null }
}

export function shouldRequestRerun(run) {
  if (!run || typeof run !== 'object') return false
  return run.status === 'completed' && run.attempt === 1 && (run.conclusion === 'failure' || run.conclusion === 'timed_out')
}

export async function requestRerun(exec, repo, runId) {
  if (!runId) throw new Error("run ID unknown")
  const { stdout } = await exec('gh', ['run', 'rerun', String(runId), '--repo', repo], { timeout: 30_000 })
  return { requested: true, output: String(stdout || '') }
}
