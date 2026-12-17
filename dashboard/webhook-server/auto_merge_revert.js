// marvin#1123: revert an auto-merged PR, with ramp reset and ticket feedback.
// Thin JS triggers that shell to lib/auto_merge_revert.py's CLI, mirroring auto_merge_recheck.js's pattern.
import { execFile } from 'child_process'
import { promisify } from 'util'
import path from 'path'

const execFileAsync = promisify(execFile)
const HERE = path.dirname(new URL(import.meta.url).pathname)
const LIB = path.resolve(HERE, '..', '..', 'lib')
const DEFAULTS = {
  exec: execFileAsync,
  python: path.resolve(LIB, '..', 'venv', 'bin', 'python'),
  script: path.join(LIB, 'auto_merge_revert.py')
}

function assertGithubPrUrl(prUrl) {
  if (typeof prUrl !== 'string' || !prUrl.startsWith('https://github.com/')) {
    throw new Error(`Not a GitHub PR URL: ${prUrl}`)
  }
}

export async function revertImpact(prUrl, { exec = DEFAULTS.exec, python = DEFAULTS.python, script = DEFAULTS.script } = {}) {
  assertGithubPrUrl(prUrl)
  try {
    const { stdout } = await exec(python, [script, 'impact', prUrl], { timeout: 60_000 })
    return JSON.parse(stdout)
  } catch (err) {
    throw new Error(`Impact check failed: ${String(err.message || err).slice(0, 200)}`)
  }
}

export async function revertPr(prUrl, reason = '', { exec = DEFAULTS.exec, python = DEFAULTS.python, script = DEFAULTS.script } = {}) {
  assertGithubPrUrl(prUrl)
  try {
    const args = ['revert', prUrl]
    if (reason) {
      args.push('--reason', reason)
    }
    const { stdout } = await exec(python, args, { timeout: 300_000 })
    return JSON.parse(stdout)
  } catch (err) {
    throw new Error(`Revert failed: ${String(err.message || err).slice(0, 200)}`)
  }
}

export async function handleRevertRequest({ action, prUrl, reason = '' }, exec = execFileAsync, python = DEFAULTS.python, script = DEFAULTS.script) {
  if (action !== 'impact' && action !== 'revert') {
    return {
      status: 400,
      body: { error: `Unknown revert action: ${action}` }
    }
  }

  try {
    assertGithubPrUrl(prUrl)
    if (action === 'impact') {
      const result = await revertImpact(prUrl, { exec, python, script })
      return { status: 200, body: result }
    } else {
      const result = await revertPr(prUrl, reason, { exec, python, script })
      return { status: result.success ? 200 : 400, body: result }
    }
  } catch (err) {
    console.error(`Revert request error for ${prUrl}:`, err)
    return {
      status: 500,
      body: { error: String(err.message || err) },
      error: `Revert request failed for ${prUrl}: ${err?.stack || err}`
    }
  }
}
