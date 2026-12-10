import { execFile } from 'child_process'
import { promisify } from 'util'
import { readdir, readFile } from 'fs/promises'
import path from 'path'
import { fileURLToPath } from 'url'

const execFileAsync = promisify(execFile)
const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_PATH = path.resolve(__dirname, '..', '..')
const CPU_LOAD_SCRIPT = path.resolve(REPO_PATH, 'lib', 'cpu_load.py')
const VENV_PYTHON = path.resolve(REPO_PATH, 'venv', 'bin', 'python')

// Regex patterns to find test files in a diff
const TEST_FILE_PATTERNS = [
  /^lib\/tests\/test_.*\.py$/,
  /^dashboard\/test\/.*\.test\.[jt]sx?$/,
]

function isTestFile(filepath) {
  return TEST_FILE_PATTERNS.some(pattern => pattern.test(filepath))
}

// Extract test files from worktree diff (similar to merge_progress.js' rerunnable pattern).
// Returns array of test file paths.
async function collectTestFiles(scratchDir, exec = execFileAsync) {
  try {
    // Get list of changed files since the base
    const { stdout } = await exec('git', ['diff', '--name-only', 'origin/main', 'HEAD'], { cwd: scratchDir })
    const changedFiles = stdout.trim().split('\n').filter(Boolean)

    // Find test files that exist and are related to changes
    const testFiles = []
    for (const file of changedFiles) {
      if (isTestFile(file)) {
        testFiles.push(file)
      }
      // Also add related test files (e.g., changes in lib/x.py -> lib/tests/test_*.py)
      const match = file.match(/^(lib)\/([^/]+)\.py$/)
      if (match) {
        const [, dir, name] = match
        const testPath = `${dir}/tests/test_${name}.py`
        if (!testFiles.includes(testPath)) {
          testFiles.push(testPath)
        }
      }
    }

    return testFiles
  } catch (err) {
    // If git diff fails, try to find all test files
    const testFiles = []
    try {
      for (const pattern of TEST_FILE_PATTERNS) {
        // Find test files in the repo
        const { stdout } = await exec('find', [scratchDir, '-type', 'f', '-name', pattern.source.replace(/\^|\$|\/|\\\//g, '')], { timeout: 5000 }).catch(() => ({ stdout: '' }))
        const files = stdout.trim().split('\n').filter(Boolean)
        for (const file of files) {
          const rel = path.relative(scratchDir, file)
          if (!testFiles.includes(rel)) testFiles.push(rel)
        }
      }
    } catch {}
    return testFiles
  }
}

// Run tests under CPU load. Returns { ok, flaky, sampled, cappedEarly, skipped, output? }.
// Tests are sampled if more than cap are found.
export async function stressCheckTests(scratchDir, {
  reps = 3,
  cap = 10,
  wallClockMs = 120_000,
  exec = execFileAsync,
  signal = null
} = {}) {
  const start = Date.now()
  const flaky = []
  const sampled = []
  let cappedEarly = false
  let output = ''

  try {
    // Collect test files
    const allTests = await collectTestFiles(scratchDir, exec)
    if (allTests.length === 0) {
      return { ok: true, flaky, sampled, cappedEarly, skipped: true }
    }

    // Sample tests if needed
    const testFilesToRun = allTests.length > cap
      ? [...allTests].sort(() => Math.random() - 0.5).slice(0, cap)
      : allTests

    if (testFilesToRun.length < allTests.length) {
      cappedEarly = true
    }

    sampled.push(...testFilesToRun)

    // Start CPU load in background
    let loadProcess
    try {
      loadProcess = exec(VENV_PYTHON, [CPU_LOAD_SCRIPT, 'start', '--seconds', String(wallClockMs / 1000)], {
        cwd: scratchDir,
        timeout: wallClockMs + 10_000
      }).catch(() => null)
    } catch {
      // CPU load starting is best-effort; if it fails, continue without it
    }

    // Run each test file multiple times under load
    for (const testFile of testFilesToRun) {
      if (signal?.aborted) break

      const wallRemaining = wallClockMs - (Date.now() - start)
      if (wallRemaining <= 0) {
        cappedEarly = true
        break
      }

      let failures = 0
      for (let rep = 0; rep < reps; rep++) {
        if (signal?.aborted) break
        if (Date.now() - start > wallClockMs) {
          cappedEarly = true
          break
        }

        const isJsTest = testFile.endsWith('.test.js') || testFile.endsWith('.test.ts') ||
                         testFile.endsWith('.test.jsx') || testFile.endsWith('.test.tsx')

        try {
          if (isJsTest) {
            // Run vitest for JS test files
            const testPath = path.join(scratchDir, testFile)
            await exec('npm', ['exec', 'vitest', 'run', testPath], {
              cwd: scratchDir,
              timeout: 60_000
            })
          } else {
            // Run pytest for Python test files
            const testPath = path.join(scratchDir, testFile)
            await exec('python', ['-m', 'pytest', testPath, '-x'], {
              cwd: scratchDir,
              env: { ...process.env, MARVIN_MERGE_GATE: '1' },
              timeout: 60_000
            })
          }
        } catch (err) {
          failures++
          output += `${testFile} failed (${rep + 1}/${reps})\n`
        }
      }

      if (failures > 0) {
        flaky.push({ file: testFile, failed: failures, total: reps })
      }
    }

    // Wait for CPU load to finish
    if (loadProcess) {
      await loadProcess.catch(() => null)
    }

    return {
      ok: flaky.length === 0,
      flaky,
      sampled,
      cappedEarly,
      skipped: sampled.length === 0,
      output: output.trim() ? output : undefined
    }
  } catch (err) {
    return {
      ok: false,
      flaky,
      sampled,
      cappedEarly,
      skipped: false,
      output: `Stress check error: ${err?.message || err}`
    }
  }
}
