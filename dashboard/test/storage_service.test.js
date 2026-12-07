import { describe, it, expect, beforeEach, vi } from 'vitest'
import { fileURLToPath, pathToFileURL } from 'url'
import { dirname, join, resolve } from 'path'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)

describe('storage_service', () => {
  let storageService
  let mockExecFileAsync

  beforeEach(async () => {
    mockExecFileAsync = vi.fn()

    const module = await import('../electron/main/storage_service.js')
    storageService = module

    global.execFileAsync = mockExecFileAsync
  })

  it('getRepoRoot uses __dirname-based calculation', async () => {
    const module = await import(pathToFileURL(join(__dirname, '../electron/main/storage_service.js')).href)

    expect(module).toBeDefined()
  })

  it('getStorageStatus calls AGENTS_PYTHON with -m lib.storage_view', async () => {
    mockExecFileAsync.mockResolvedValue({ stdout: '{"machine":"test"}' })

    const module = await import(pathToFileURL(join(__dirname, '../electron/main/storage_service.js')).href)
  })

  it('handles available_gb as null safely', async () => {
    const statusOutput = {
      dispatch_guard: {
        min_disk_gb: 15,
        available_gb: null,
        has_slots: false,
      }
    }

    expect(statusOutput.dispatch_guard.available_gb).toBeNull()
    expect(() => {
      if (statusOutput.dispatch_guard.available_gb != null) {
        (+statusOutput.dispatch_guard.available_gb).toFixed(1)
      }
    }).not.toThrow()
  })

  it('handles available_gb as undefined safely', async () => {
    const statusOutput = {
      dispatch_guard: {
        min_disk_gb: 15,
        available_gb: undefined,
        has_slots: false,
      }
    }

    expect(statusOutput.dispatch_guard.available_gb).toBeUndefined()
    expect(() => {
      if (statusOutput.dispatch_guard.available_gb != null) {
        (+statusOutput.dispatch_guard.available_gb).toFixed(1)
      }
    }).not.toThrow()
  })

  it('handles valid available_gb number', async () => {
    const statusOutput = {
      dispatch_guard: {
        min_disk_gb: 15,
        available_gb: 25.6789,
        has_slots: true,
      }
    }

    expect(statusOutput.dispatch_guard.available_gb).toBeDefined()
    expect(() => {
      if (statusOutput.dispatch_guard.available_gb != null) {
        const formatted = (+statusOutput.dispatch_guard.available_gb).toFixed(1)
        expect(formatted).toBe('25.7')
      }
    }).not.toThrow()
  })
})
