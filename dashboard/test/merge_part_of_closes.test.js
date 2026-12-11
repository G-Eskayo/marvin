// A hand-finished pipeline draft keeps "Part of #N" and merges, so GitHub never closes its ticket and the ticket goes
// back to the queue (marvin#1702: six tickets on 2026-12-10). The merge queue is the one place every approved merge
// passes, and it already holds the PR's branch and body, so it rewrites the line to "Closes #N" just before merging.
import { describe, it, expect, vi } from 'vitest'
import { partOfToCloses, closeTicketOnMerge } from '../webhook-server/merge.js'

const REPO = 'G-Eskayo/marvin'
const PR = 'https://github.com/G-Eskayo/marvin/pull/1558'

describe('partOfToCloses', () => {
  it('rewrites "Part of" to "Closes" on the ticket\'s own pipeline branch', () => {
    const body = 'Part of G-Eskayo/marvin#1542\n\nBuilt by the MR pipeline.'
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1542', body, REPO)).toBe('Closes G-Eskayo/marvin#1542\n\nBuilt by the MR pipeline.')
  })

  it('leaves a hand-made branch alone: "Part of" there is partial work', () => {
    expect(partOfToCloses('fix/workshop-search', 'Part of #1542', REPO)).toBeNull()
  })

  it('leaves a body that already closes the ticket alone', () => {
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1542', 'Closes G-Eskayo/marvin#1542\nPart of #1542', REPO)).toBeNull()
  })

  it('only rewrites the line naming this branch\'s ticket, never another ticket', () => {
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1542', 'Part of #1676', REPO)).toBeNull()
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1542', 'Part of #1676\nPart of #1542', REPO)).toBe('Part of #1676\nCloses #1542')
  })

  it('never matches another repo\'s pipeline branch or a longer number', () => {
    expect(partOfToCloses('pipeline/g-eskayo/clarity-captions#1542', 'Part of #1542', REPO)).toBeNull()
    expect(partOfToCloses('pipeline/g-eskayo/marvin#15420', 'Part of #1542', REPO)).toBeNull()
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1542', 'Part of #15420', REPO)).toBeNull()
  })

  it('copes with missing values', () => {
    expect(partOfToCloses(null, 'Part of #1', REPO)).toBeNull()
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1', null, REPO)).toBeNull()
    expect(partOfToCloses('pipeline/g-eskayo/marvin#1', 'Part of #1', null)).toBeNull()
  })
})

describe('closeTicketOnMerge', () => {
  it('edits the PR body once when it needs it', async () => {
    const exec = vi.fn(async () => ({ stdout: '' }))
    expect(await closeTicketOnMerge(PR, 'pipeline/g-eskayo/marvin#1542', 'Part of #1542', exec)).toBe(true)
    expect(exec).toHaveBeenCalledWith('gh', ['pr', 'edit', PR, '--body', 'Closes #1542'])
  })

  it('makes no call when nothing needs rewriting', async () => {
    const exec = vi.fn()
    expect(await closeTicketOnMerge(PR, 'fix/x', 'Part of #1542', exec)).toBe(false)
    expect(exec).not.toHaveBeenCalled()
  })

  it('a refused edit never blocks the merge (the ticket scan closes the ticket later)', async () => {
    const exec = vi.fn(async () => { throw new Error('HTTP 502') })
    await expect(closeTicketOnMerge(PR, 'pipeline/g-eskayo/marvin#1542', 'Part of #1542', exec)).resolves.toBe(false)
  })
})
