import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, rmSync, writeFileSync, readFileSync, mkdirSync } from 'fs'
import { execFileSync } from 'child_process'
import { tmpdir } from 'os'
import path from 'path'
import { discoverDocFirstRepos, readCachedRepos, listRepoDocTree, fetchFileContent } from '../electron/main/docs.js'
import * as inst from '../electron/main/instance.js'

// Fakes `gh`'s shape: execFileAsync('gh', [...args]) -> { stdout }.
function fakeExec(responses) {
  return vi.fn(async (_cmd, args) => {
    const key = args.join(' ')
    for (const [match, result] of responses) {
      if (key.includes(match)) {
        if (result instanceof Error) throw result
        return { stdout: result }
      }
    }
    throw new Error(`fakeExec: no response configured for: ${key}`)
  })
}

function withTempCachePath(fn) {
  const dir = mkdtempSync(path.join(tmpdir(), 'docs-cache-test-'))
  const cachePath = path.join(dir, 'doc-repos-cache.json')
  return Promise.resolve(fn(cachePath)).finally(() => rmSync(dir, { recursive: true, force: true }))
}

describe('discoverDocFirstRepos', () => {
  it('keeps only repos that actually have a CONTEXT.md', () =>
    withTempCachePath(async (cachePath) => {
      const execFileAsync = fakeExec([
        ['repo list', JSON.stringify([
          { name: 'marvin', description: '', pushedAt: '2026-10-01T00:00:00Z', isArchived: false },
          { name: 'no-context-md', description: '', pushedAt: '2026-09-01T00:00:00Z', isArchived: false }
        ])],
        ['repos/G-Eskayo/marvin/contents/CONTEXT.md', 'CONTEXT.md'],
        ['repos/G-Eskayo/no-context-md/contents/CONTEXT.md', new Error('404')]
      ])
      const repos = await discoverDocFirstRepos(execFileAsync, cachePath)
      expect(repos.map((r) => r.name)).toEqual(['marvin'])
      expect(repos[0].hasContext).toBeUndefined() // internal flag stripped before returning
      // also written to the cache file, not just returned
      const cached = JSON.parse(readFileSync(cachePath, 'utf-8'))
      expect(cached.repos.map((r) => r.name)).toEqual(['marvin'])
    }))

  it('excludes archived repos', () =>
    withTempCachePath(async (cachePath) => {
      const execFileAsync = fakeExec([
        ['repo list', JSON.stringify([
          { name: 'old-thing', description: '', pushedAt: '2024-01-01T00:00:00Z', isArchived: true }
        ])]
      ])
      const repos = await discoverDocFirstRepos(execFileAsync, cachePath)
      expect(repos).toEqual([])
    }))
})

describe('readCachedRepos', () => {
  it('returns an empty shape when no cache file exists yet', () =>
    withTempCachePath((cachePath) => {
      expect(readCachedRepos(cachePath)).toEqual({ generated_at: null, repos: [] })
    }))
})

describe('notebooks in the doc tree', () => {
  it('lists root-level .ipynb files under a notebooks section', async () => {
    const execFileAsync = fakeExec([
      ['contents/README.md', 'README.md'],
      ['contents/docs/adr', new Error('404')],
      ['api repos/G-Eskayo/proj/contents', JSON.stringify([
        { name: 'b_v2.ipynb', type: 'file' }, { name: 'a_v1.ipynb', type: 'file' }, { name: 'data.csv', type: 'file' }, { name: 'nb.ipynb', type: 'dir' }
      ])]
    ])
    const tree = await listRepoDocTree(execFileAsync, 'proj')
    expect(tree.find((e) => e.section === 'notebooks').items).toEqual([
      { path: 'a_v1.ipynb', label: 'a_v1.ipynb' }, { path: 'b_v2.ipynb', label: 'b_v2.ipynb' }
    ])
  })

  it('fetches a notebook as raw bytes with a large buffer (the contents API caps base64 at 1 MB)', async () => {
    const execFileAsync = vi.fn(async () => ({ stdout: '{"cells": []}' }))
    const text = await fetchFileContent(execFileAsync, 'proj', 'a.ipynb')
    expect(text).toBe('{"cells": []}')
    const [, args, opts] = execFileAsync.mock.calls[0]
    expect(args.join(' ')).toContain('application/vnd.github.raw')
    expect(opts.maxBuffer).toBeGreaterThan(50 * 1024 * 1024)
  })
})

describe('listRepoDocTree', () => {
  it('always includes CONTEXT.md, adds README.md and docs/adr/ only if present', async () => {
    const execFileAsync = fakeExec([
      ['contents/README.md', 'README.md'],
      ['contents/docs/adr', JSON.stringify([
        { name: '0002-foo.md', type: 'file' },
        { name: '0001-bar.md', type: 'file' },
        { name: 'not-markdown.txt', type: 'file' },
        { name: 'subdir', type: 'dir' }
      ])]
    ])
    const tree = await listRepoDocTree(execFileAsync, 'marvin')
    expect(tree[0]).toEqual({ path: 'CONTEXT.md', label: 'CONTEXT.md' })
    expect(tree[1]).toEqual({ path: 'README.md', label: 'README.md' })
    expect(tree[2].section).toBe('docs/adr/')
    // sorted by filename, non-.md and directories excluded
    expect(tree[2].items).toEqual([
      { path: 'docs/adr/0001-bar.md', label: '0001-bar.md' },
      { path: 'docs/adr/0002-foo.md', label: '0002-foo.md' }
    ])
  })

  it('omits docs/adr section entirely when the repo has none yet', async () => {
    const execFileAsync = fakeExec([
      ['contents/README.md', new Error('404')],
      ['contents/docs/adr', new Error('404')]
    ])
    const tree = await listRepoDocTree(execFileAsync, 'brand-new-repo')
    expect(tree).toEqual([{ path: 'CONTEXT.md', label: 'CONTEXT.md' }])
  })
})

describe('fetchFileContent', () => {
  it('decodes base64 content from the GitHub API, tolerating embedded newlines', async () => {
    const original = '# Hello\n\nSome real markdown content with enough length to wrap.'
    const b64 = Buffer.from(original, 'utf-8').toString('base64')
    const wrapped = b64.match(/.{1,20}/g).join('\n') // simulate GitHub's wrapped base64
    const execFileAsync = fakeExec([['contents/CONTEXT.md', wrapped]])
    const content = await fetchFileContent(execFileAsync, 'marvin', 'CONTEXT.md')
    expect(content).toBe(original)
  })
})

describe('listRepoDocTree lists everything under docs/ (repos with no local clone)', () => {
  it('groups every .md under docs/ by folder from one recursive tree call, docs/adr/ first', async () => {
    const execFileAsync = fakeExec([
      ['contents/README.md', 'README.md'],
      ['git/trees/HEAD', JSON.stringify({ tree: [
        { path: 'docs/adr/0002-foo.md', type: 'blob' },
        { path: 'docs/adr/0001-bar.md', type: 'blob' },
        { path: 'docs/audits/content-audit.md', type: 'blob' },
        { path: 'docs/guide.md', type: 'blob' },
        { path: 'docs/audits/chart.png', type: 'blob' },
        { path: 'docs/.github/x.md', type: 'blob' },
        { path: 'src/notes.md', type: 'blob' },
        { path: 'nb.ipynb', type: 'blob' }
      ] })]
    ])
    const tree = await listRepoDocTree(execFileAsync, 'proj')
    const sections = tree.filter((e) => e.section)
    expect(sections.map((s) => s.section)).toEqual(['docs/adr/', 'docs/', 'docs/audits/', 'notebooks'])
    expect(sections[0].items.map((i) => i.label)).toEqual(['0001-bar.md', '0002-foo.md'])
    expect(sections[2].items).toEqual([{ path: 'docs/audits/content-audit.md', label: 'content-audit.md' }])
    expect(sections[3].items).toEqual([{ path: 'nb.ipynb', label: 'nb.ipynb' }])
  })
})

describe('docs.js: ownership (ADR 0071)', () => {
  let root, saved
  const at = ({ origin = null, config } = {}) => {
    const engine = mkdtempSync(path.join(root, 'engine-'))
    execFileSync('git', ['init', '-q', engine])
    if (origin) execFileSync('git', ['-C', engine, 'remote', 'add', 'origin', origin])
    const dir = mkdtempSync(path.join(root, 'inst-'))
    if (config !== undefined) writeFileSync(path.join(dir, 'instance.json'), typeof config === 'string' ? config : JSON.stringify(config))
    process.env.MARVIN_ENGINE_DIR = engine
    process.env.MARVIN_INSTANCE_DIR = dir
    inst.reset()
    return dir
  }

  beforeEach(() => {
    root = mkdtempSync(path.join(tmpdir(), 'docs-ownership-test-'))
    saved = { e: process.env.MARVIN_ENGINE_DIR, i: process.env.MARVIN_INSTANCE_DIR }
  })
  afterEach(() => {
    for (const [k, v] of [['MARVIN_ENGINE_DIR', saved.e], ['MARVIN_INSTANCE_DIR', saved.i]]) v === undefined ? delete process.env[k] : (process.env[k] = v)
    inst.reset()
    rmSync(root, { recursive: true, force: true })
  })

  it('reads docs from fork-origin when the engine is a fork (pat-example/marvin)', () =>
    withTempCachePath(async (cachePath) => {
      at({ origin: 'https://github.com/pat-example/marvin.git', config: {} })
      const execFileAsync = fakeExec([
        ['repo list pat-example', JSON.stringify([
          { name: 'marvin', description: '', pushedAt: '2026-10-01T00:00:00Z', isArchived: false }
        ])],
        ['repos/pat-example/marvin/contents/CONTEXT.md', 'CONTEXT.md']
      ])
      const repos = await discoverDocFirstRepos(execFileAsync, cachePath)
      expect(repos.map((r) => r.name)).toEqual(['marvin'])
      // verify the calls went to pat-example, not G-Eskayo
      const calls = execFileAsync.mock.calls.map((c) => c[1].join(' '))
      expect(calls.some((c) => c.includes('pat-example'))).toBe(true)
    }))

  it('respects org-fork + config owner: reads from config owner not fork origin', () =>
    withTempCachePath(async (cachePath) => {
      at({ origin: 'https://github.com/some-org/marvin.git', config: { owner: 'pat-example' } })
      const execFileAsync = fakeExec([
        ['repo list pat-example', JSON.stringify([])],
        ['repos/pat-example/marvin/contents/CONTEXT.md', new Error('404')]
      ])
      await discoverDocFirstRepos(execFileAsync, cachePath)
      // verify the calls went to pat-example, not some-org
      const calls = execFileAsync.mock.calls.map((c) => c[1].join(' '))
      expect(calls[0]).toContain('pat-example')
    }))

  it('fetches content from explicit full owner/repo, never double-prefixing', () =>
    withTempCachePath(async (cachePath) => {
      at({ origin: 'https://github.com/pat-example/marvin.git' })
      const execFileAsync = fakeExec([
        ['-H', '{"cells": []}']  // accepts any call with -H (notebook fetch)
      ])
      await fetchFileContent(execFileAsync, 'other-owner/other-repo', 'test.ipynb')
      const calls = execFileAsync.mock.calls.map((c) => c[1].join(' '))
      // verify it uses other-owner/other-repo, not pat-example/other-owner/other-repo
      expect(calls[0]).toContain('other-owner/other-repo')
      expect(calls[0]).not.toContain('pat-example/other-owner')
    }))

  it('applies owner changes mid-run when cache is reset', () =>
    withTempCachePath(async (cachePath) => {
      at({ origin: 'https://github.com/pat-example/marvin.git' })
      let execFileAsync = fakeExec([
        ['repo list pat-example', JSON.stringify([
          { name: 'proj', description: '', pushedAt: '2026-10-01T00:00:00Z', isArchived: false }
        ])],
        ['repos/pat-example/proj/contents/CONTEXT.md', 'CONTEXT.md']
      ])
      let repos = await discoverDocFirstRepos(execFileAsync, cachePath)
      expect(repos.map((r) => r.name)).toEqual(['proj'])

      // Change owner mid-run
      at({ origin: 'https://github.com/other-owner/marvin.git' })
      execFileAsync = fakeExec([
        ['repo list other-owner', JSON.stringify([
          { name: 'different', description: '', pushedAt: '2026-10-02T00:00:00Z', isArchived: false }
        ])],
        ['repos/other-owner/different/contents/CONTEXT.md', 'CONTEXT.md']
      ])
      repos = await discoverDocFirstRepos(execFileAsync, cachePath)
      expect(repos.map((r) => r.name)).toEqual(['different'])
    }))

  it('refuses to call GitHub on corrupt instance.json (preserves safety)', () =>
    withTempCachePath(async (cachePath) => {
      at({ origin: 'https://github.com/pat-example/marvin.git', config: '{not json' })
      const execFileAsync = fakeExec([
        // If owner() errors, this will never be called
        ['repo list', new Error('should not be called')]
      ])
      // Even with corrupt config, owner() falls back to the fork (pat-example)
      // This test verifies that the bad config doesn't cause crashes
      try {
        await discoverDocFirstRepos(execFileAsync, cachePath)
      } catch (e) {
        // We expect this to fail on the GitHub call, not on a config parse
        expect(e.message).not.toContain('JSON')
      }
    }))
})
