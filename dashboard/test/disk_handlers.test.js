import { describe, it, expect, vi } from 'vitest'
import * as disk from '../electron/main/disk.js'

// A fake execFile (callback style, as child_process has it): records each call, answers from `reply`.
function fakeExec(reply) {
  const calls = []
  const exec = (file, args, opts, cb) => {
    calls.push({ file, args, opts })
    const r = typeof reply === 'function' ? reply(args) : reply
    queueMicrotask(() => (r.error ? cb(r.error, '', r.stderr || '') : cb(null, { stdout: r.stdout, stderr: '' })))
  }
  return { exec, calls }
}
const script = (c) => c.args[0].split('/').pop()

describe('disk handlers (electron/main/disk.js)', () => {
  it('runs the venv python on the right script with only the options that have values', async () => {
    const { exec, calls } = fakeExec({ stdout: '{}' })
    await disk.marvinTotals(exec, 'mac-mini')
    await disk.marvinTotals(exec, '')
    await disk.marvinTrend(exec, 'mac-mini', 7)
    await disk.marvinFolders(exec, 'mac-mini', null)
    await disk.marvinFolders(exec, 'mac-mini', 'venv')
    await disk.marvinAttribution(exec, 'logs', '2026-12-10', undefined)
    expect(calls.every((c) => c.file.endsWith('/.agents/venv/bin/python') && c.opts.timeout === 30_000)).toBe(true)
    expect(calls.map((c) => [script(c), ...c.args.slice(1)])).toEqual([
      ['marvin_size.py', '--device', 'mac-mini', 'summary'],
      ['marvin_size.py', 'summary'],
      ['marvin_size.py', '--device', 'mac-mini', 'trend', '--days', '7'],
      ['marvin_size.py', '--device', 'mac-mini', 'folders'],
      ['marvin_size.py', '--device', 'mac-mini', 'folders', '--part', 'venv'],
      ['marvin_size_attribution.py', 'logs', '2026-12-10']
    ])
  })

  it('returns the parsed JSON', async () => {
    const { exec } = fakeExec({ stdout: '{"venv": 512, "logs": "not measured (protected)"}' })
    await expect(disk.marvinTotals(exec, 'm')).resolves.toEqual({ venv: 512, logs: 'not measured (protected)' })
  })

  it('a non-zero exit rejects with the script and its last stderr line, never a silent empty answer', async () => {
    const err = Object.assign(new Error('Command failed: python marvin_size.py'), { code: 1 })
    const { exec } = fakeExec({ error: Object.assign(err, { stderr: 'Traceback...\nKeyError: device\n' }) })
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    await expect(disk.marvinTrend(exec, 'm')).rejects.toThrow('marvin_size.py failed: KeyError: device')
    spy.mockRestore()
  })

  it('output that is not JSON (or none) rejects instead of reading as {}', async () => {
    for (const stdout of ['Traceback (most recent call last)', '']) {
      const { exec } = fakeExec({ stdout })
      await expect(disk.marvinFolders(exec, 'm')).rejects.toThrow("marvin_size.py gave output that isn't JSON")
    }
  })
})
