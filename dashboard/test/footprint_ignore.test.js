import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'
import { isFootprintIgnored, sharedFiles } from '../webhook-server/merge.js'

// marvin#1677: the merge gate's shared-files retest and lib/footprint.py leave out the same regenerated and stamped
// files, read from one list (config/footprint-ignore.json). The list's own examples are checked here and in
// lib/tests/test_footprint.py, so the two languages can't drift apart.
const here = path.dirname(fileURLToPath(import.meta.url))
const list = JSON.parse(readFileSync(path.join(here, '..', '..', 'config', 'footprint-ignore.json'), 'utf8'))

describe('the shared footprint ignore list', () => {
  it.each(list.examples.ignored)('ignores %s', (p) => expect(isFootprintIgnored(p)).toBe(true))
  it.each(list.examples.kept)('keeps %s', (p) => expect(isFootprintIgnored(p)).toBe(false))
  it('treats an unreadable list as empty, never as "ignore everything"', () => {
    expect(isFootprintIgnored('lib/a.py', { patterns: null })).toBe(false)
  })
})

describe('sharedFiles leaves the ignored files out', () => {
  it('drops a lockfile and the version stamp both sides changed, keeps real files', async () => {
    const exec = async (cmd, args) => {
      if (args[0] === 'fetch') return { stdout: '' }
      if (args[0] === 'merge-base') return { stdout: 'base\n' }
      const to = args[3]
      return { stdout: to === 'origin/main' ? 'package-lock.json\nVERSION\nlib/a.py\nlib/main_only.py\n' : 'package-lock.json\nVERSION\nlib/a.py\n' }
    }
    expect(await sharedFiles('pr', exec, '/repo', 'main')).toEqual(['lib/a.py'])
  })
})
