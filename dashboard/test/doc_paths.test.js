import { describe, it, expect, vi } from 'vitest'
import { docsWatchTargets, isDocMarkdown } from '../electron/main/doc_paths.js'
import { join } from 'path'

describe('docsWatchTargets', () => {
  describe('pure shape tests', () => {
    it('returns an array of exactly 4 targets', () => {
      const targets = docsWatchTargets('/repo')
      expect(Array.isArray(targets)).toBe(true)
      expect(targets).toHaveLength(4)
    })

    it('each target has dir, match, and optional recursive properties', () => {
      const targets = docsWatchTargets('/repo')
      for (const t of targets) {
        expect(t).toHaveProperty('dir')
        expect(t).toHaveProperty('match')
        expect(typeof t.dir).toBe('string')
        expect(typeof t.match).toBe('function')
      }
    })

    it('first target matches CONTEXT.md and README.md at repo root', () => {
      const targets = docsWatchTargets('/repo')
      const rootMatch = targets[0].match
      expect(rootMatch('CONTEXT.md')).toBe(true)
      expect(rootMatch('README.md')).toBe(true)
      expect(rootMatch('OTHER.md')).toBe(false)
      expect(rootMatch('docs/adr/0001.md')).toBe(false)
    })

    it('second target is docs dir with recursive: true', () => {
      const targets = docsWatchTargets('/repo')
      const docsTarget = targets[1]
      expect(docsTarget.dir).toBe(join('/repo', 'docs'))
      expect(docsTarget.recursive).toBe(true)
    })

    it('second target match function uses isDocMarkdown', () => {
      const targets = docsWatchTargets('/repo')
      const docsMatch = targets[1].match
      // Files watched under docs/ are relative to docs dir, so adr/0001.md becomes docs/adr/0001.md in isDocMarkdown
      expect(docsMatch('adr/0001.md')).toBe(true)
      expect(docsMatch('guides/setup.md')).toBe(true)
      expect(docsMatch('.cache/ignore.md')).toBe(false)
      expect(docsMatch('something.txt')).toBe(false)
    })

    it('last two targets match git refs (always true)', () => {
      const targets = docsWatchTargets('/repo')
      const headsMatch = targets[2].match
      const originsMatch = targets[3].match
      expect(headsMatch('main')).toBe(true)
      expect(headsMatch('feature/x')).toBe(true)
      expect(headsMatch('anything')).toBe(true)
      expect(originsMatch('origin/main')).toBe(true)
      expect(originsMatch('anything')).toBe(true)
    })
  })

  describe('trigger-hub-wired tests', () => {
    it('all match functions accept triggerHub callback string argument', () => {
      const targets = docsWatchTargets('/repo')
      for (const t of targets) {
        // triggerHub passes String(name) to match, so it should accept strings
        expect(() => {
          t.match('somefile.md')
          t.match('main')
          t.match('')
        }).not.toThrow()
      }
    })

    it('targets can be used with triggerHub.watchFiles shape', () => {
      const targets = docsWatchTargets('/repo')
      for (const t of targets) {
        expect(t).toHaveProperty('dir')
        expect(t).toHaveProperty('match')
        // recursive is optional, so it's ok if undefined
        expect(t.recursive === true || t.recursive === undefined).toBe(true)
      }
    })

    it('recursive flag is correctly set for docs target only', () => {
      const targets = docsWatchTargets('/repo')
      const recursive = targets.map((t) => t.recursive)
      expect(recursive).toEqual([undefined, true, undefined, undefined])
    })

    it('multiple repos generate independent watch targets', () => {
      const targets1 = docsWatchTargets('/repo1')
      const targets2 = docsWatchTargets('/repo2')
      expect(targets1).toHaveLength(4)
      expect(targets2).toHaveLength(4)
      // Directories should be different
      expect(targets1[0].dir).not.toBe(targets2[0].dir)
      expect(targets1[1].dir).not.toBe(targets2[1].dir)
      // But match functions should work the same way
      expect(targets1[0].match('CONTEXT.md')).toBe(targets2[0].match('CONTEXT.md'))
    })
  })
})
