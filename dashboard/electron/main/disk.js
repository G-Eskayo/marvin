import { homedir } from 'os'
import path from 'path'
import { execFile } from 'child_process'
import { promisify } from 'util'

const VENV_PYTHON = path.join(homedir(), '.agents', 'venv', 'bin', 'python')
const DISK_CATEGORIES_SCRIPT = path.join(homedir(), '.agents', 'lib', 'disk_categories.py')
const MARVIN_SIZE_SCRIPT = path.join(homedir(), '.agents', 'lib', 'marvin_size.py')
const MARVIN_ATTRIBUTION_SCRIPT = path.join(homedir(), '.agents', 'lib', 'marvin_size_attribution.py')

const execFileAsync = promisify(execFile)

async function runPythonScript(scriptPath, args = []) {
  try {
    const { stdout } = await execFileAsync(VENV_PYTHON, [scriptPath, ...args], { timeout: 30_000 })
    return JSON.parse(String(stdout || '{}'))
  } catch (err) {
    console.error(`[disk.js] ${path.basename(scriptPath)} error:`, err.message)
    throw err
  }
}

export async function diskCategories(_execFile, device) {
  return runPythonScript(DISK_CATEGORIES_SCRIPT, ['--device', device || ''])
}

export async function marvinTotals(_execFile, device) {
  return runPythonScript(MARVIN_SIZE_SCRIPT, ['--device', device || '', 'summary'])
}

export async function marvinTrend(_execFile, device, days = 30) {
  return runPythonScript(MARVIN_SIZE_SCRIPT, ['--device', device || '', 'trend', '--days', String(days)])
}

export async function marvinFolders(_execFile, device, part) {
  return runPythonScript(MARVIN_SIZE_SCRIPT, ['--device', device || '', 'folders', '--part', part || ''])
}

export async function marvinAttribution(_execFile, part, date, device) {
  return runPythonScript(MARVIN_ATTRIBUTION_SCRIPT, [part, date, '--device', device || ''])
}
