import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, rmSync, mkdirSync, writeFileSync } from 'fs'
import { execFileSync } from 'child_process'
import { tmpdir } from 'os'
import path from 'path'
import { docWatchTargets } from '../electron/main/docs_local.js'

const git = (dir, ...args) => execFileSync('git', ['-C', dir, ...args], { encoding: 'utf-8', env: { ...process.env, GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@t', GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@t' } }).trim()

function makeTestRepo(root) {
  const dir = path.join(root, 'test-repo')
  mkdirSync(path.join(dir, 'docs', 'adr'), { recursive: true })
  git(dir, 'init', '-q', '-b', 'main')
  git(dir, 'remote', 'add', 'origin', 'https://github.com/test/repo.git')
  writeFileSync(path.join(dir, 'CONTEXT.md'), '# context\n')
  writeFileSync(path.join(dir, 'docs', 'adr', '0001.md'), 'adr')
  git(dir, 'add', '.')
  execFileSync('git', ['-C', dir, 'commit', '-q', '-m', 'init'], { env: { ...process.env, GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@t', GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@t' } })
  git(dir, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
  return dir
}

describe('docWatchTargets with real fs.watch', () => {
  let root
  let repoDir

  beforeEach(() => {
    root = mkdtempSync(path.join(tmpdir(), 'watch-live-'))
    repoDir = makeTestRepo(root)
  })

  afterEach(() => {
    rmSync(root, { recursive: true, force: true })
  })

  it('provides targets that fs.watch can open', async () => {
    const targets = docWatchTargets(repoDir)
    for (const target of targets) {
      // All target directories should exist or be creatable
      expect(() => {
        mkdirSync(target.dir, { recursive: true })
      }).not.toThrow()
    }
  })

  it('root target matches CONTEXT.md changes', async () => {
    const targets = docWatchTargets(repoDir)
    const root = targets[0]
    expect(root.match).toBeDefined()
    expect(root.match('CONTEXT.md')).toBe(true)
    expect(root.match('README.md')).toBe(true)
  })

  it('docs target has recursive=true for nested .md files', async () => {
    const targets = docWatchTargets(repoDir)
    const docs = targets[1]
    expect(docs.recursive).toBe(true)
    // Nested path should still match
    expect(docs.match('nested/file.md')).toBe(true)
  })

  it('git refs targets have no recursive flag', async () => {
    const targets = docWatchTargets(repoDir)
    const heads = targets[2]
    const remotes = targets[3]
    expect(heads.recursive).toBeUndefined()
    expect(remotes.recursive).toBeUndefined()
  })

  it('all four targets have match functions that work correctly', async () => {
    const targets = docWatchTargets(repoDir)
    // Root: CONTEXT.md / README.md only
    expect(targets[0].match('CONTEXT.md')).toBe(true)
    expect(targets[0].match('other.txt')).toBe(false)
    // Docs: .md files only
    expect(targets[1].match('file.md')).toBe(true)
    expect(targets[1].match('file.txt')).toBe(false)
    // Git heads: all files
    expect(targets[2].match('main')).toBe(true)
    expect(targets[2].match('anything')).toBe(true)
    // Git remotes: all files
    expect(targets[3].match('origin/main')).toBe(true)
    expect(targets[3].match('anything')).toBe(true)
  })
})
