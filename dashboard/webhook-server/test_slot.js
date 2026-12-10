import { spawn, execFile } from 'child_process'
import { promisify } from 'util'
import { existsSync } from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
export const TEST_SLOT_SCRIPT = path.resolve(__dirname, '..', '..', 'lib', 'test_slot.py')
const VENV_PYTHON = path.resolve(__dirname, '..', '..', 'venv', 'bin', 'python')
// A worktree or a gate copy has no venv of its own; test_slot.py needs only the standard library.
const PYTHON = existsSync(VENV_PYTHON) ? VENV_PYTHON : 'python3'

// marvin#940: hold this machine's one test slot (lib/test_slot.py) from Node, which has no flock: a small holder
// process takes it and keeps it until we close its stdin (or this process dies, which closes it too). Resolves
// { held, release } once held. Inside a held slot (MARVIN_TEST_SLOT set), or when the holder can't start, nothing is
// waited for: a broken holder must never stop a merge.
// unref: the holder never keeps this process alive (vitest.config.js); it ends with us, its stdin closing.
export function holdTestSlot(args, { spawnFn = spawn, python = PYTHON, script = TEST_SLOT_SCRIPT, unref = false } = {}) {
  const none = { held: false, release: async () => {} }
  if (process.env.MARVIN_TEST_SLOT) return Promise.resolve(none)
  return new Promise((resolve) => {
    let child
    try {
      child = spawnFn(python, [script, ...args], { stdio: ['pipe', 'pipe', 'inherit'] })
    } catch { resolve(none); return }
    let answered = false
    const exited = new Promise((r) => { child.once('exit', r); child.once('error', r) })
    const answer = (v) => { if (!answered) { answered = true; resolve(v) } }
    child.once('error', () => answer(none))
    child.once('exit', () => answer(none))
    let out = ''
    child.stdout.on('data', (b) => {
      out += b
      if (out.includes('held\n')) {
        if (unref) { child.unref(); child.stdin.unref?.(); child.stdout.unref?.() }
        answer({ held: true, release: async () => { try { child.stdin.end() } catch { /* gone already */ } await exited } })
      }
    })
  })
}

// A whole run (no file or name filter) is heavy and takes the slot; `vitest run test/x.test.js` is small and never waits.
export function vitestIsHeavy(argv = process.argv) {
  const i = argv.findIndex((a) => /(^|\/)vitest(\.m?js)?$/.test(a))
  return !argv.slice(i + 1).some((a) => !a.startsWith('-') && a !== 'run' && a !== 'watch')
}

// marvin#940, from vitest.config.js in the main process before any worker starts. A whole run waits for this machine's
// slot (behind a merge or another run) and holds it until vitest exits. Either way MARVIN_TEST_SLOT is set, so workers,
// the tests and anything they start pass straight through instead of queueing on the real slot.
export async function takeSlotForVitest(argv = process.argv, { hold = holdTestSlot, python, testDir } = {}) {
  // From here on the tests see a slot of their own: none waits on, or reads, this machine's real merges and runs.
  const isolate = () => { process.env.MARVIN_TEST_SLOT_DIR = testDir || path.join(process.env.HOME || '/tmp', '.cache', 'marvin', 'test-slot') }
  if (process.env.MARVIN_TEST_SLOT) { isolate(); return }
  if (vitestIsHeavy(argv)) {
    await hold(['hold', '--what', 'vitest (dashboard)'], { unref: true, ...(python ? { python } : {}) })
    process.env.MARVIN_TEST_SLOT = 'vitest (dashboard)'
  } else {
    process.env.MARVIN_TEST_SLOT = 'vitest (small run, not queued)'
  }
  isolate()
}

// marvin#1628: how many workers this vitest run may start, always set by vitest.config.js. On 2026-12-07 a build's
// unsized run (vitest's default, one worker per core) put ~49 GB of workers on the 16 GB Mini and it kernel-panicked.
// test_slot.py sizes it to free memory at a vitest worker's real footprint; an explicit MARVIN_TEST_WORKERS (the gate's,
// sized for pytest) can only lower it. Unreadable: the small safe number, never the per-core default.
export const UNKNOWN_VITEST_WORKERS = 2
const positive = (v) => (/^[1-9]\d*$/.test(String(v ?? '').trim()) ? Number(String(v).trim()) : null)

export async function vitestWorkers({ env = process.env, run = promisify(execFile), python = PYTHON, script = TEST_SLOT_SCRIPT } = {}) {
  const explicit = positive(env.MARVIN_TEST_WORKERS)
  let sized = null
  try { sized = positive((await run(python, [script, 'workers', '--runner', 'vitest'], { timeout: 20_000 }))?.stdout) } catch { /* unreadable */ }
  if (sized === null) return explicit ?? UNKNOWN_VITEST_WORKERS
  return explicit === null ? sized : Math.min(explicit, sized)
}
