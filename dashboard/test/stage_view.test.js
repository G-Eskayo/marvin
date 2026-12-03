import { describe, it, expect, beforeEach } from 'vitest'
import { redactLabel, buildTrayLabel, buildEdgeLabel, resetRedactionCounters } from '../src/lib/stage_view.js'

describe('stage_view utilities', () => {
  beforeEach(() => {
    resetRedactionCounters()
  })
  describe('redactLabel', () => {
    it('returns original name when stage view is inactive', () => {
      expect(redactLabel(false, 'ticket #123', 'memory')).toBe('ticket #123')
      expect(redactLabel(false, 'finance-os', 'projects', 'PRIVATE')).toBe('finance-os')
    })

    it('redacts ticket names when stage view is active', () => {
      expect(redactLabel(true, 'ticket #123', 'memory')).toBe('Skill')
    })

    it('appends counter for subsequent items in the same category', () => {
      // After the first Skill, the next one should be "Skill 2"
      redactLabel(true, 'ticket #111', 'memory')
      expect(redactLabel(true, 'ticket #222', 'memory')).toBe('Skill 2')
    })

    it('redacts file names when stage view is active', () => {
      expect(redactLabel(true, 'src/index.js', 'file')).toBe('File')
    })

    it('redacts private projects when stage view is active', () => {
      expect(redactLabel(true, 'finance-os', 'projects', 'PRIVATE')).toBe('Project')
    })

    it('does not redact public projects even when stage view is active', () => {
      expect(redactLabel(true, 'marvin', 'projects', 'PUBLIC')).toBe('marvin')
    })

    it('redacts various categories to their generic labels', () => {
      expect(redactLabel(true, 'some-name', 'quality')).toBe('Quality')
      expect(redactLabel(true, 'some-name', 'research')).toBe('Research')
      expect(redactLabel(true, 'some-name', 'agents')).toBe('Agent')
      expect(redactLabel(true, 'some-name', 'cross-machine')).toBe('Device')
    })

    it('falls back to "Item" for unknown categories', () => {
      expect(redactLabel(true, 'unknown-name', 'unknown-category')).toBe('Item')
    })
  })

  describe('buildTrayLabel', () => {
    it('shows full label with filename when stage view is inactive', () => {
      const node = { name: 'ticket #123', id: 'node-1' }
      expect(buildTrayLabel(false, node, 'src/helpers.js')).toBe('ticket #123 · helpers.js')
    })

    it('shows full label without filename when stage view is inactive', () => {
      const node = { name: 'ticket #456', id: 'node-2' }
      expect(buildTrayLabel(false, node, null)).toBe('ticket #456')
    })

    it('shows redacted label without filename when stage view is active', () => {
      const node = { name: 'ticket #789', id: 'node-3', cat: 'memory' }
      expect(buildTrayLabel(true, node, 'src/index.js')).toBe('Skill')
    })

    it('falls back to id when node has no name', () => {
      const node = { id: 'node-4', cat: 'memory' }
      expect(buildTrayLabel(false, node, 'src/index.js')).toBe('node-4 · index.js')
      expect(buildTrayLabel(true, node, 'src/index.js')).toBe('Skill')
    })

    it('shows redacted label without filename even with multiple items in same category', () => {
      const node1 = { name: 'ticket #111', id: 'node-5', cat: 'memory' }
      const node2 = { name: 'ticket #222', id: 'node-6', cat: 'memory' }
      expect(buildTrayLabel(true, node1, 'src/file1.js')).toBe('Skill')
      expect(buildTrayLabel(true, node2, 'src/file2.js')).toBe('Skill 2')
    })
  })

  describe('buildEdgeLabel', () => {
    it('shows full label with filename when stage view is inactive', () => {
      expect(buildEdgeLabel(false, 'src/utils/helpers.js')).toBe('touched src/utils/helpers.js')
    })

    it('shows generic label without filename when stage view is active', () => {
      expect(buildEdgeLabel(true, 'src/utils/helpers.js')).toBe('File touched')
    })
  })
})
