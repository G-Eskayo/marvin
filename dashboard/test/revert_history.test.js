import { describe, it, expect } from 'vitest'
import { mkdtempSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { appendRevert, readRevertHistory } from '../webhook-server/revert_history.js'

const PR = (n, repo = 'G-Eskayo/marvin') => `https://github.com/${repo}/pull/${n}`
const tmp = () => mkdtempSync(path.join(tmpdir(), 'revert-hist-'))

describe('revert_history', () => {
  it('records a revert and reads it back', () => {
    const d = tmp()
    const file = path.join(d, 'revert-history.jsonl')
    appendRevert(PR(123), 'test reason', { file, now: () => new Date('2026-12-13T12:00:00Z') })
    const result = readRevertHistory({ revertFile: file })
    expect(result).toHaveLength(1)
    expect(result[0].pr_url).toBe(PR(123))
    expect(result[0].reason).toBe('test reason')
  })

  it('appends multiple reverts', () => {
    const d = tmp()
    const file = path.join(d, 'revert-history.jsonl')
    appendRevert(PR(1), 'reason 1', { file, now: () => new Date('2026-12-13T12:00:00Z') })
    appendRevert(PR(2), 'reason 2', { file, now: () => new Date('2026-12-13T12:01:00Z') })
    const result = readRevertHistory({ revertFile: file })
    expect(result).toHaveLength(2)
  })

  it('truncates long reasons', () => {
    const d = tmp()
    const file = path.join(d, 'revert-history.jsonl')
    const longReason = 'a'.repeat(300)
    appendRevert(PR(1), longReason, { file, now: () => new Date('2026-12-13T12:00:00Z') })
    const result = readRevertHistory({ revertFile: file })
    expect(result[0].reason.length).toBeLessThanOrEqual(200)
  })

  it('appendRevert never throws (recording must not break anything)', () => {
    expect(() => appendRevert(PR(1), 'reason', { file: '/dev/null/nope/x.jsonl' })).not.toThrow()
  })
})
