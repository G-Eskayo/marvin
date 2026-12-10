import { describe, it, expect, afterEach, vi } from 'vitest'
import { mkdtempSync, writeFileSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { readHealthStatus, readHealthStatusFresh } from '../electron/main/health.js'

const NOW = Date.now()
const tempDirs = []

function makeTempDir() {
  const dir = mkdtempSync(path.join(tmpdir(), 'health-status-'))
  tempDirs.push(dir)
  return dir
}

afterEach(() => {
  tempDirs.forEach((dir) => rmSync(dir, { recursive: true, force: true }))
  tempDirs.length = 0
})

describe('readHealthStatus', () => {
  it('returns copy metadata for missing health file', () => {
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const status = readHealthStatus(statusPath, () => ({}), () => ({}))
    expect(status.overall).toBe('grey')
    expect(status.copy).toBeDefined()
    expect(status.copy.host).toBeNull()
    expect(status.copy.legacy).toBe(false) // missing is a separate flag from legacy
  })

  it('includes copy metadata with host and age for valid health file', () => {
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const healthData = {
      host: 'mac-mini-1',
      generated_at: new Date(NOW - 2 * 60 * 1000).toISOString(),
      tolerance_s: 1200,
      overall: 'green',
      checks: []
    }
    writeFileSync(statusPath, JSON.stringify(healthData))
    const status = readHealthStatus(statusPath, () => ({}), () => ({}))
    expect(status.overall).toBe('green')
    expect(status.copy).toBeDefined()
    expect(status.copy.host).toBe('mac-mini-1')
    expect(status.copy.ageS).toBe(120)
    expect(status.copy.stale).toBe(false)
    expect(status.copy.legacy).toBe(false)
  })

  it('treats legacy copy (no host) same as missing', () => {
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const legacy = {
      generated_at: new Date(NOW - 86400000).toISOString(),
      overall: 'green',
      checks: []
    }
    writeFileSync(statusPath, JSON.stringify(legacy))
    const status = readHealthStatus(statusPath, () => ({}), () => ({}))
    expect(status.overall).toBe('grey')
    expect(status.copy.legacy).toBe(true)
  })

  it('includes hostLabel resolved from registry via hardware_uuid', () => {
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const healthData = {
      host: 'old-name-before-the-rename',       // only the hardware UUID can match the registry entry
      hardware_uuid: 'U-MINI',
      generated_at: new Date(NOW - 2 * 60 * 1000).toISOString(),
      tolerance_s: 1200,
      overall: 'green',
      checks: []
    }
    writeFileSync(statusPath, JSON.stringify(healthData))
    const machineNamesMap = () => ({ 'mac-mini-1': 'Mac mini' })
    const registry = () => ({ 'mac-mini-1': { hardware_uuid: 'U-MINI', display_name: 'Primary Host' } })
    const status = readHealthStatus(statusPath, machineNamesMap, registry)
    expect(status.copy.hostLabel).toBe('Mac mini')
  })

  it('handles missing registry gracefully', () => {
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const healthData = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: new Date(NOW - 2 * 60 * 1000).toISOString(),
      tolerance_s: 1200,
      overall: 'green',
      checks: []
    }
    writeFileSync(statusPath, JSON.stringify(healthData))
    const machineNamesMap = () => ({})
    const registry = () => null
    const status = readHealthStatus(statusPath, machineNamesMap, registry)
    expect(status.copy.host).toBe('mac-mini-1')
    expect(status.copy.hostLabel).toBeNull()
  })
})

describe('readHealthStatusFresh', () => {
  it('adds producerLabel for fresh read', async () => {
    const mockPeers = {
      read: vi.fn().mockResolvedValue({
        value: { generated_at: new Date(NOW - 2 * 60 * 1000).toISOString(), overall: 'green', checks: [] },
        host: 'mac-mini-1',
        hardware_uuid: 'U-MINI',
        ageS: 120,
        stale: false,
        legacy: false,
        toleranceS: 1200,
        from: 'peer',
        producerUnreachable: false,
        missing: false
      })
    }
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const machineNamesMap = () => ({ 'mac-mini-1': 'Mac mini' })
    const registry = () => ({ 'mac-mini-1': { hardware_uuid: 'U-MINI' } })
    const status = await readHealthStatusFresh(mockPeers, statusPath, () => 'mac-mini-1', machineNamesMap, registry)
    expect(status.copy.from).toBe('peer')
    expect(status.copy.producerUnreachable).toBe(false)
    expect(status.copy.producerLabel).toBe('Mac mini')
  })

  it('handles missing health from fresh read with copy metadata', async () => {
    const mockPeers = {
      read: vi.fn().mockResolvedValue({
        value: null,
        missing: true,
        from: 'peer',
        producerUnreachable: false
      })
    }
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const machineNamesMap = () => ({})
    const registry = () => ({})
    const status = await readHealthStatusFresh(mockPeers, statusPath, null, machineNamesMap, registry)
    expect(status.overall).toBe('grey')
    expect(status.copy).toBeDefined()
    expect(status.copy.from).toBe('peer')
  })

  it('flags producer unreachable in copy', async () => {
    const mockPeers = {
      read: vi.fn().mockResolvedValue({
        value: { generated_at: new Date(NOW - 2 * 60 * 1000).toISOString(), overall: 'green', checks: [] },
        host: 'mac-mini-1',
        ageS: 120,
        stale: false,
        legacy: false,
        from: 'cache',
        producerUnreachable: true,
        missing: false
      })
    }
    const dir = makeTempDir()
    const statusPath = path.join(dir, 'health-status.json')
    const machineNamesMap = () => ({})
    const registry = () => ({})
    const status = await readHealthStatusFresh(mockPeers, statusPath, null, machineNamesMap, registry)
    expect(status.copy.producerUnreachable).toBe(true)
  })
})
