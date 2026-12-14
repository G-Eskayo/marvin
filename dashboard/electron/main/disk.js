import { homedir } from 'os'
import path from 'path'
import { execFile } from 'child_process'
import { promisify } from 'util'

const VENV_PYTHON = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const DISK_CATEGORIES_SCRIPT = path.join(homedir(), '.agents', 'lib', 'disk_categories.py')
const MARVIN_SIZE_SCRIPT = path.join(homedir(), '.agents', 'lib', 'marvin_size.py')
const MARVIN_ATTRIBUTION_SCRIPT = path.join(homedir(), '.agents', 'lib', 'marvin_size_attribution.py')

// `exec` is execFile (callback style), injectable for tests. A failed run (non-zero exit, timeout) and output that
// isn't JSON both reject with the script's name and why, so the panel shows an error instead of a wrong number.
async function runPythonScript(exec, scriptPath, args = []) {
  const name = path.basename(scriptPath)
  let stdout
  try {
    ({ stdout } = await promisify(exec || execFile)(VENV_PYTHON, [scriptPath, ...args], { timeout: 30_000 }))
  } catch (err) {
    const why = String(err?.stderr || '').trim().split('\n').pop() || err?.message || String(err)
    console.error(`[disk.js] ${name} failed:`, why)
    throw new Error(`${name} failed: ${why}`)
  }
  try {
    return JSON.parse(String(stdout ?? ''))
  } catch {
    throw new Error(`${name} gave output that isn't JSON: ${String(stdout ?? '').slice(0, 120)}`)
  }
}

// An option is passed only with a value: `--device ''` or `--part ''` would ask for nothing in particular.
const opt = (flag, value) => (value === undefined || value === null || value === '' ? [] : [flag, String(value)])

export async function diskCategories(exec, device) {
  return runPythonScript(exec, DISK_CATEGORIES_SCRIPT, opt('--device', device))
}

export async function marvinTotals(exec, device) {
  return runPythonScript(exec, MARVIN_SIZE_SCRIPT, [...opt('--device', device), 'summary'])
}

export async function marvinTrend(exec, device, days = 30) {
  return runPythonScript(exec, MARVIN_SIZE_SCRIPT, [...opt('--device', device), 'trend', '--days', String(days)])
}

// No part: every part's folders, as { part: { folder: kb } }; with one, that part's { folder: kb }.
export async function marvinFolders(exec, device, part) {
  return runPythonScript(exec, MARVIN_SIZE_SCRIPT, [...opt('--device', device), 'folders', ...opt('--part', part)])
}

export async function marvinAttribution(exec, part, date, device) {
  return runPythonScript(exec, MARVIN_ATTRIBUTION_SCRIPT, [part, date, ...opt('--device', device)])
}
