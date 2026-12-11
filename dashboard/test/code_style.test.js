// The dashboard's code style on the lines a PR adds (marvin#1679). The Rules check (lib/rule_checks.py `style`) runs
// scripts/style_check.mjs against the PR's base; these tests pin what it selects and what it leaves alone. Untouched
// lines never fail, so no PR has to reformat a whole file.
import { describe, expect, it } from 'vitest'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { addedLines, applyFixes, checkStyle, keepAdded, styleFiles } from '../scripts/style_check.mjs'

describe('styleFiles: which changed files are judged', () => {
  it('keeps added, modified and renamed dashboard JS/JSX, and skips deleted ones', () => {
    const status = [
      'A\tdashboard/src/new.jsx', 'M\tdashboard/test/x.test.js', 'D\tdashboard/src/gone.js',
      'R087\tdashboard/src/old.js\tdashboard/src/renamed.js', 'M\tlib/foo.py', 'M\tdashboard/src/styles.css',
      'M\tdashboard/webhook-server/merge.mjs'
    ].join('\n')
    expect(styleFiles(status)).toEqual(['dashboard/src/new.jsx', 'dashboard/test/x.test.js', 'dashboard/src/renamed.js',
      'dashboard/webhook-server/merge.mjs'])
  })

  it('never judges vendored, built or installed code', () => {
    const status = ['M\tdashboard/src/vendor/motion-14.8.0.js', 'A\tdashboard/dist/app.js', 'A\tdashboard/out/main.js',
      'A\tdashboard/node_modules/x/index.js'].join('\n')
    expect(styleFiles(status)).toEqual([])
  })

  it('reads empty or junk input as nothing to judge', () => {
    expect(styleFiles('')).toEqual([])
    expect(styleFiles(undefined)).toEqual([])
    expect(styleFiles('garbage line without a tab')).toEqual([])
  })

  it('keeps paths with spaces whole', () => {
    expect(styleFiles('A\tdashboard/src/a file.jsx')).toEqual(['dashboard/src/a file.jsx'])
  })
})

describe('addedLines: the new line numbers from a zero-context diff', () => {
  it('reads single lines, runs and several hunks', () => {
    const diff = ['@@ -3 +3 @@', '-a', '+b', '@@ -10,0 +11,3 @@', '+x', '+y', '+z', '@@ -20,2 +23 @@', '-p', '-q', '+r'].join('\n')
    expect([...addedLines(diff)]).toEqual([3, 11, 12, 13, 23])
  })

  it('counts nothing for a pure deletion', () => {
    expect([...addedLines('@@ -5,2 +4,0 @@\n-a\n-b')]).toEqual([])
  })

  it('reads no hunks as no lines', () => {
    expect([...addedLines('')]).toEqual([])
    expect([...addedLines(undefined)]).toEqual([])
  })
})

describe('keepAdded: only problems on added lines fail', () => {
  const msgs = [{ line: 2, ruleId: 'quotes' }, { line: 9, ruleId: 'semi' }, { line: 4, ruleId: null, fatal: true }]
  it('drops problems on untouched lines', () => {
    expect(keepAdded(msgs, new Set([2]))).toEqual([{ line: 2, ruleId: 'quotes' }])
  })
  it('keeps everything in a new file', () => {
    expect(keepAdded(msgs, 'all')).toHaveLength(3)
  })
  it('keeps a parse error on an added line, drops one on an old line', () => {
    expect(keepAdded(msgs, new Set([4]))).toEqual([{ line: 4, ruleId: null, fatal: true }])
    expect(keepAdded(msgs, new Set([1]))).toEqual([])
  })
})

describe('applyFixes', () => {
  it('applies fixes last first and skips overlapping ones', () => {
    const text = 'abcdef'
    const msgs = [{ fix: { range: [0, 1], text: 'A' } }, { fix: { range: [4, 6], text: 'EF' } }, { fix: { range: [3, 5], text: 'X' } }, {}]
    expect(applyFixes(text, msgs)).toBe('AbcdEF')
  })
})

// A real repo with a real base, so git's own diff and eslint's own rules decide (no mocks).
function repo() {
  const dir = mkdtempSync(join(tmpdir(), 'style-'))
  const git = (...a) => execFileSync('git', a, { cwd: dir, encoding: 'utf8' })
  git('init', '-q', '-b', 'main'); git('config', 'user.email', 't@t'); git('config', 'user.name', 't')
  execFileSync('mkdir', ['-p', join(dir, 'dashboard/src')])
  writeFileSync(join(dir, 'dashboard/src/old.js'), 'const a = "legacy double quotes";\nexport default a\n')
  git('add', '-A'); git('commit', '-qm', 'base')
  return { dir, git, base: git('rev-parse', 'HEAD').trim() }
}

describe('checkStyle against a real repo', () => {
  it('passes a branch that only adds clean lines to a file with legacy style', async () => {
    const { dir, git, base } = repo()
    writeFileSync(join(dir, 'dashboard/src/old.js'), 'const a = "legacy double quotes";\nexport const b = \'clean\'\nexport default a\n')
    git('commit', '-qam', 'add a clean line')
    expect((await checkStyle({ repo: dir, base })).problems).toEqual([])
  })

  it('fails the added lines that break the style, naming file, line and rule', async () => {
    const { dir, git, base } = repo()
    writeFileSync(join(dir, 'dashboard/src/new.jsx'), 'export const x = "double";\nexport const y = <a href=\'z\' />\n')
    git('add', '-A'); git('commit', '-qm', 'new file')
    const { problems } = await checkStyle({ repo: dir, base })
    expect(problems.map((p) => `${p.file}:${p.line} ${p.ruleId}`).sort()).toEqual([
      'dashboard/src/new.jsx:1 quotes', 'dashboard/src/new.jsx:1 semi', 'dashboard/src/new.jsx:2 jsx-quotes'])
  })

  it('judges nothing when the branch deletes a file', async () => {
    const { dir, git, base } = repo()
    git('rm', '-q', 'dashboard/src/old.js'); git('commit', '-qm', 'delete')
    expect((await checkStyle({ repo: dir, base })).problems).toEqual([])
  })

  it('--fix fixes only the added lines and leaves the legacy line as it was', async () => {
    const { dir, git, base } = repo()
    writeFileSync(join(dir, 'dashboard/src/old.js'), 'const a = "legacy double quotes";\nexport const b = "new";\nexport default a\n')
    const { problems } = await checkStyle({ repo: dir, base, fix: true })
    expect(problems).toEqual([])
    expect(readFileSync(join(dir, 'dashboard/src/old.js'), 'utf8')).toBe(
      'const a = "legacy double quotes";\nexport const b = \'new\'\nexport default a\n')
    expect(git('status', '--porcelain').trim()).toBe('M dashboard/src/old.js')
  })

  it('sees what is staged but not committed yet (the builder runs it before committing)', async () => {
    const { dir, git, base } = repo()
    writeFileSync(join(dir, 'dashboard/src/new.js'), 'export const x = "double"\n')
    git('add', '-A')
    const { problems } = await checkStyle({ repo: dir, base })
    expect(problems.map((p) => p.ruleId)).toEqual(['quotes'])
  })

  it('refuses clearly when the base is not a commit it knows', async () => {
    const { dir } = repo()
    await expect(checkStyle({ repo: dir, base: 'deadbeef' })).rejects.toThrow(/base/i)
  })

  it('--fix rewrites only style, and the fixed file then passes', async () => {
    const { dir, git, base } = repo()
    writeFileSync(join(dir, 'dashboard/src/new.js'), 'export const x = "double";\n')
    git('add', '-A'); git('commit', '-qm', 'new')
    await checkStyle({ repo: dir, base, fix: true })
    git('commit', '-qam', 'fixed')
    expect((await checkStyle({ repo: dir, base })).problems).toEqual([])
  })
})
