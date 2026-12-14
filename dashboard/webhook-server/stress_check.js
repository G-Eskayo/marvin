import { execFile, spawn } from 'child_process'
import { existsSync } from 'fs'
import { promisify } from 'util'
import path from 'path'
import { fileURLToPath } from 'url'
import { GATE_INFRA } from './failure.js'

const execFileAsync = promisify(execFile)
const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_PATH = path.resolve(__dirname, '..', '..')
const CPU_LOAD_SCRIPT = path.resolve(REPO_PATH, 'lib', 'cpu_load.py')
// The engine's venv, as the gate's own checks use it (merge.js VENV_PYTHON): a bare `python` may have no pytest.
export const VENV_PYTHON = path.resolve(REPO_PATH, 'venv', 'bin', 'python')

const TEST_FILE_PATTERNS = [
  /^lib\/tests\/test_.*\.py$/,
  /^dashboard\/test\/.*\.test\.[jt]sx?$/,
]

function isTestFile(filepath) {
  return TEST_FILE_PATTERNS.some((pattern) => pattern.test(filepath))
}

const isJsTest = (file) => /\.test\.[jt]sx?$/.test(file)

// The test files a PR adds or changes, plus lib/tests/test_<name>.py for a changed lib/<name>.py, only where they
// exist in the checkout: a deleted test (git lists it too) or a module with no test of its own would be a path pytest
// can't find, failing every rep and reading as a flake. A diff that can't be read gives nothing to stress.
export async function collectTestFiles(scratchDir, { exec = execFileAsync, base = 'origin/main', exists = existsSync } = {}) {
  let stdout
  try {
    ({ stdout } = await exec('git', ['diff', '--name-only', '--diff-filter=d', base, 'HEAD'], { cwd: scratchDir }))
  } catch {
    return []
  }
  const wanted = []
  for (const file of String(stdout).trim().split('\n').filter(Boolean)) {
    if (isTestFile(file)) wanted.push(file)
    const match = file.match(/^lib\/([^/]+)\.py$/)
    if (match) wanted.push(`lib/tests/test_${match[1]}.py`)
  }
  return [...new Set(wanted)].filter((file) => exists(path.join(scratchDir, file)))
}

// pytest's exit codes 2-5 (interrupted, internal error, usage error, nothing collected) and vitest's load/parse
// errors mean the file couldn't run at all: a malformed test, never a flake.
const JS_MALFORMED = /SyntaxError|Failed to (load|parse)|Transform failed|No test files found/i
function outcomeOf(err, js) {
  if (!err) return 'pass'
  const text = `${err.stdout || ''}\n${err.stderr || ''}\n${err.message || ''}`
  if (GATE_INFRA.test(text)) return 'infra'
  if (js ? JS_MALFORMED.test(text) : [2, 3, 4, 5].includes(err.code)) return 'malformed'
  return 'fail'
}

// The load generator, a child we can stop: it runs for at most the wall-clock budget, and is stopped as soon as the
// reps are done, so a quick stress step holds the test slot for its own time only, never the whole budget.
function startLoad(seconds, cwd) {
  const child = spawn(VENV_PYTHON, [CPU_LOAD_SCRIPT, 'start', '--seconds', String(seconds)], { cwd, stdio: 'ignore' })
  child.on('error', () => {}) // best effort: no load generator is a weaker stress test, not a failed one
  return { stop: () => { try { child.kill('SIGTERM') } catch { /* already gone */ } } }
}

// Run the PR's test files `reps` times each under CPU load, serially, within `wallClockMs`. Returns
// { ok, skipped, sampled, cappedEarly, ran, flaky, failing, malformed, infra, output }:
//   flaky     failed in some reps but not all (0 < failed < total): the timing-only flake this step exists for
//   failing   failed every rep: a real failure under load, not a flake
//   malformed couldn't be collected or loaded at all
//   infra     the machine failed (a GATE_INFRA signature): never the PR's fault
// cappedEarly: the time cap stopped it before every sampled file had all its reps (`ran` says how many each got).
export async function stressCheckTests(scratchDir, {
  reps = 3,
  cap = 10,
  wallClockMs = 120_000,
  exec = execFileAsync,
  base = 'origin/main',
  exists = existsSync,
  load = startLoad,
  env = process.env,
  signal = null,
  now = Date.now,
  random = Math.random
} = {}) {
  const start = now()
  const result = { ok: true, skipped: false, sampled: [], cappedEarly: false, ran: {}, flaky: [], failing: [], malformed: [], infra: [], output: undefined }
  let output = ''
  let generator = null
  try {
    const allTests = await collectTestFiles(scratchDir, { exec, base, exists })
    if (allTests.length === 0) return { ...result, skipped: true }

    const toRun = allTests.length > cap ? [...allTests].sort(() => random() - 0.5).slice(0, cap) : allTests
    result.sampled = toRun
    if (toRun.length < allTests.length) output += `sampled ${toRun.length} of ${allTests.length} test files\n`

    generator = load(Math.ceil(wallClockMs / 1000), scratchDir)
    const pyEnv = { ...env, PATH: [path.dirname(VENV_PYTHON), env.PATH].filter(Boolean).join(path.delimiter), MARVIN_MERGE_GATE: '1' }

    for (const testFile of toRun) {
      const js = isJsTest(testFile)
      const outcomes = []
      for (let rep = 0; rep < reps; rep++) {
        if (signal?.aborted || now() - start >= wallClockMs) {
          result.cappedEarly = true
          break
        }
        let err = null
        try {
          if (js) {
            const rel = path.relative('dashboard', testFile)
            await exec('npm', ['exec', '--', 'vitest', 'run', rel], { cwd: path.join(scratchDir, 'dashboard'), env, timeout: 60_000 })
          } else {
            await exec(VENV_PYTHON, ['-m', 'pytest', testFile, '-x', '-q', '-p', 'no:cacheprovider'], { cwd: scratchDir, env: pyEnv, timeout: 60_000 })
          }
        } catch (e) {
          err = e
        }
        const outcome = outcomeOf(err, js)
        outcomes.push(outcome)
        if (outcome !== 'pass') output += `${testFile} rep ${rep + 1}/${reps}: ${outcome}\n`
        if (outcome === 'infra') {
          const said = `${err.stdout || ''}\n${err.stderr || ''}\n${err.message || ''}`.match(GATE_INFRA)
          result.infra.push({ file: testFile, said: said ? said[0] : 'infra' })
          break
        }
        if (outcome === 'malformed') break // one rep is enough to know it can't load
      }
      result.ran[testFile] = outcomes.length
      if (outcomes.includes('infra')) continue
      const failed = outcomes.filter((o) => o === 'fail').length
      if (outcomes.includes('malformed')) result.malformed.push({ file: testFile })
      else if (failed > 0 && failed < outcomes.length) result.flaky.push({ file: testFile, failed, total: outcomes.length })
      else if (failed > 0) result.failing.push({ file: testFile, failed, total: outcomes.length })
      if (result.cappedEarly) break
    }
    if (result.cappedEarly) {
      const done = Object.entries(result.ran).map(([f, n]) => `${f} ${n}/${reps}`).join(', ')
      output += `stopped at the ${Math.round(wallClockMs / 1000)} s cap before every file had ${reps} runs (${done || 'none ran'})\n`
    }
    result.ok = !result.flaky.length && !result.failing.length && !result.malformed.length && !result.infra.length
    result.output = output.trim() ? output : undefined
    return result
  } catch (err) {
    return { ...result, ok: false, error: `Stress check error: ${err?.message || err}`, output: output || undefined }
  } finally {
    generator?.stop()
  }
}

// What the gate does with a result: null to carry on (with the progress line already set), or the Error to throw.
// The headers decide summarizeGateFailure's code: "Stress check failed" is GATE_FLAKY; "could not run" carries a
// GATE_INFRA signature; "found failing tests" is GATE_TESTS_FAILED.
export function stressVerdict(result, { base = 'main', progress = () => {} } = {}) {
  if (result.skipped) {
    progress('stress', 'skipped', { detail: 'no test files changed' })
    return null
  }
  if (result.error) { // the stress step itself broke: say so, never send a PR back for our own tool
    progress('stress', 'skipped', { detail: `not run: ${result.error}`, logDetail: true })
    return null
  }
  const tail = result.output ? `\n\n${result.output.trim()}` : ''
  const err = (message) => Object.assign(new Error(message), { stdout: result.output || '', stderr: '' })
  if (result.infra.length) {
    progress('stress', 'failed')
    return err(`Stress check could not run after rebasing onto ${base}:\n\n${result.infra.map((i) => `${i.file}: ${i.said}`).join('\n')}${tail}`)
  }
  if (result.malformed.length || result.failing.length) {
    progress('stress', 'failed')
    const lines = [
      ...result.malformed.map((m) => `malformed: ${m.file} could not be collected or loaded`),
      ...result.failing.map((f) => `fails under load: ${f.file} failed ${f.failed} of ${f.total} runs`)
    ]
    return err(`Stress check found failing tests after rebasing onto ${base}:\n\n${lines.join('\n')}${tail}`)
  }
  if (result.flaky.length) {
    progress('stress', 'failed')
    return err(`Stress check failed after rebasing onto ${base}:\n\n${result.flaky.map((t) => `flaky: ${t.file} failed ${t.failed} of ${t.total} runs`).join('\n')}${tail}`)
  }
  progress('stress', 'done', result.cappedEarly
    ? { detail: `stopped at the time cap: ${Object.values(result.ran).reduce((a, b) => a + b, 0)} runs, not every file got all its reps`, logDetail: true }
    : { detail: `${result.sampled.length} test file(s), no flakes` })
  return null
}
