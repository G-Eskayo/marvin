// Stress-testing for newly added tests in a PR: runs them under concurrent load to find
// race conditions and flakiness before merging.
//
// The theory (Gil 2026-11-30): a test written in an MR may pass once but fail under
// concurrent load, exposing races. Run the new tests with concurrent load (10+ workers,
// each running the full suite) to smoke them before the PR lands.

import { execFile } from 'child_process'
import { promisify } from 'util'
import path from 'path'
import { fileURLToPath } from 'url'

const execFileAsync = promisify(execFile)
const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_PATH = path.resolve(__dirname, '..', '..')
const LOAD_GENERATOR_SCRIPT = path.resolve(__dirname, '..', '..', 'lib', 'load_generator.py')
const VENV_PYTHON = path.resolve(__dirname, '..', '..', 'venv', 'bin', 'python')

// How many concurrent workers to run during stress testing
const STRESS_WORKERS = 10
// How many seconds each worker gets (the stress test runs for about N * STRESS_TIMEOUT / STRESS_WORKERS total)
const STRESS_TIMEOUT_SEC = 300
// Which tests to stress: Python tests, vitest unchanged (for now; vitest is slower)
const STRESS_HEADER = '[STRESS]'

// What files changed in the PR, by running git diff against the base branch.
export async function changedTestFiles(cwd, base = 'main', exec = execFileAsync) {
  try {
    // --diff-filter=AM: only Added or Modified (skip deleted/renamed)
    // Pattern: test_*.py at any depth, not conftest.py or other helpers
    const { stdout } = await exec('git', ['diff', '--name-only', '--diff-filter=AM', `origin/${base}`, 'HEAD'], { cwd })
    const changed = new Set(String(stdout).split('\n').map((l) => l.trim()).filter(Boolean))
    // Only the Python test files: test_*.py pattern, skip conftest and other fixtures
    return Array.from(changed).filter((f) => /test_[^/]*\.py$/.test(f))
  } catch {
    return []
  }
}

// Runs the stress test: each worker runs pytest on the same files repeatedly.
// Returns { ok, reason? } where ok=true means all workers passed, false means at least one timed out or failed.
export async function stressChangedTests(cwd, testFiles, exec = execFileAsync, python = VENV_PYTHON, workers = STRESS_WORKERS, timeoutSec = STRESS_TIMEOUT_SEC) {
  if (!testFiles || !testFiles.length) {
    // No new tests to stress
    return { ok: true, reason: null }
  }

  // Build pytest command as separate args (not joined) to avoid shell injection
  const pytestArgs = ['-m', 'pytest', '-q', '--tb=short', ...testFiles]

  try {
    // Run with the load generator: pass all the pytest args safely via argv (after --)
    // This avoids shell injection when file paths contain special characters
    const result = await exec(python, [
      LOAD_GENERATOR_SCRIPT,
      'run',
      '--workers', String(workers),
      '--max-seconds', String(timeoutSec),
      '--verbose',
      '--',
      python,
      ...pytestArgs
    ], { cwd, maxBuffer: 1024 * 1024 * 10 }) // 10 MB buffer for large output

    return { ok: true }
  } catch (err) {
    // Distinguish infra errors (missing venv, ENOENT, maxBuffer) from test failures
    const isInfraError = err.code === 'ENOENT' || err.message?.includes('ENOENT') || err.message?.includes('no such file')
    if (isInfraError) {
      return {
        ok: false,
        reason: `${STRESS_HEADER} Stress test infrastructure error: ${String(err?.message || err).slice(0, 200)}`,
        failingTests: [],
        infraError: true
      }
    }

    const output = String(err?.stdout || err?.stderr || err?.message || '')
    // Extract which tests failed: strip the error message after ' - '
    const failingTests = output.split('\n')
      .filter((line) => /^FAILED/.test(line))
      .slice(0, 10)
      .map((line) => line.replace(/^FAILED\s+/, '').replace(/\s+-\s+.*$/, ''))

    return {
      ok: false,
      reason: `${STRESS_HEADER} Stress test failed:\n\n${output}`,
      failingTests
    }
  }
}

export { STRESS_HEADER, STRESS_WORKERS, STRESS_TIMEOUT_SEC }
