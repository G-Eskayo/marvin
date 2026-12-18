import { describe, it, expect, vi } from 'vitest'
import { addLabelOrCreate } from '../webhook-server/gh_label.js'

describe('addLabelOrCreate: create missing labels and add them', () => {
  it('label already exists: add directly (happy path)', async () => {
    const exec = vi.fn(async () => ({ stdout: '' }))
    const targetArgs = ['issue', 'edit', '123', '--repo', 'org/repo']
    await addLabelOrCreate(exec, targetArgs, 'approved-look')
    expect(exec).toHaveBeenCalledOnce()
    expect(exec).toHaveBeenCalledWith('gh', ['issue', 'edit', '123', '--repo', 'org/repo', '--add-label', 'approved-look'])
  })

  it('label not found: create it, then add', async () => {
    const calls = []
    const exec = vi.fn(async (cmd, args) => {
      calls.push(args)
      // First call fails with "not found"
      if (calls.length === 1) throw new Error('label not found')
      // Create call succeeds
      if (args[1] === 'create') return { stdout: '' }
      // Retry add succeeds
      return { stdout: '' }
    })
    const targetArgs = ['issue', 'edit', '123', '--repo', 'org/repo']
    await addLabelOrCreate(exec, targetArgs, 'new-label')
    expect(calls).toHaveLength(3)
    expect(calls[0]).toEqual(['issue', 'edit', '123', '--repo', 'org/repo', '--add-label', 'new-label'])
    expect(calls[1]).toEqual(['label', 'create', 'new-label', '--repo', 'org/repo'])
    expect(calls[2]).toEqual(['issue', 'edit', '123', '--repo', 'org/repo', '--add-label', 'new-label'])
  })

  it('label create fails with "already exists": proceed without error', async () => {
    const calls = []
    const exec = vi.fn(async (cmd, args) => {
      calls.push(args)
      // Add fails with "not found"
      if (calls.length === 1) throw new Error('label not found')
      // Create fails with "already exists"
      if (args[1] === 'create') throw new Error('label already exists')
      // Retry add succeeds
      return { stdout: '' }
    })
    const targetArgs = ['issue', 'edit', '123', '--repo', 'org/repo']
    await addLabelOrCreate(exec, targetArgs, 'concurrent-label')
    expect(calls).toHaveLength(3)
  })

  it('add fails with non-"not found" error: rethrow immediately', async () => {
    const exec = vi.fn(async () => { throw new Error('authentication failed') })
    const targetArgs = ['issue', 'edit', '123', '--repo', 'org/repo']
    await expect(addLabelOrCreate(exec, targetArgs, 'some-label')).rejects.toThrow('authentication failed')
    expect(exec).toHaveBeenCalledOnce()
  })

  it('label create fails with error other than "already exists": rethrow', async () => {
    const calls = []
    const exec = vi.fn(async (cmd, args) => {
      calls.push(args)
      // Add fails with "not found"
      if (calls.length === 1) throw new Error('label not found')
      // Create fails with something unexpected
      if (args[1] === 'create') throw new Error('repository not found')
      return { stdout: '' }
    })
    const targetArgs = ['issue', 'edit', '123', '--repo', 'org/repo']
    await expect(addLabelOrCreate(exec, targetArgs, 'some-label')).rejects.toThrow('repository not found')
    expect(calls).toHaveLength(2)
  })

  it('repo not in targetArgs: rethrow the original error', async () => {
    const exec = vi.fn(async () => { throw new Error('label not found') })
    const targetArgs = ['issue', 'edit', '123'] // missing --repo
    await expect(addLabelOrCreate(exec, targetArgs, 'some-label')).rejects.toThrow('label not found')
    expect(exec).toHaveBeenCalledOnce()
  })
})
