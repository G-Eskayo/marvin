import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, writeFileSync, rmSync, mkdirSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { readHealthStatus, readHealthStatusFresh } from '../electron/main/health.js'

const NOW = new Date('2026-11-10T12:00:00Z')

function tree({ health, registry = {}, selfId = null } = {}) {
  const root = mkdtempSync(path.join(tmpdir(), 'health-status-'))
  const healthPath = path.join(root, 'logs', 'health-status.json')
  mkdirSync(path.dirname(healthPath), { recursive: true })
  if (health !== undefined) writeFileSync(healthPath, typeof health === 'string' ? health : JSON.stringify(health))

  const machineNames = {}
  for (const [id, info] of Object.entries(registry)) {
    machineNames[id] = info.label || info.display_name || id
  }

  return {
    healthPath,
    registry,
    machineNames,
    done: () => rmSync(root, { recursive: true, force: true })
  }
}

describe('readHealthStatus', () => {
  it('attaches copy metadata including hostLabel for a fresh snapshot', () => {
    const t = tree({
      health: {
        host: 'mac-mini-1',
        hardware_uuid: 'ABC-123',
        generated_at: '2026-11-10T11:58:00Z',
        tolerance_s: 1200,
        overall: 'green',
        checks: []
      },
      registry: { 'mac-mini-1': { label: 'Desktop Mac', hardware_uuid: 'ABC-123' } }
    })
    const result = readHealthStatus(t.healthPath, t.registry, t.machineNames, NOW.getTime())
    expect(result.copy).toMatchObject({
      host: 'mac-mini-1',
      ageS: 120,
      stale: false,
      legacy: false,
      missing: false,
      hostLabel: 'Desktop Mac',
      toleranceS: 1200
    })
    t.done()
  })

  it('treats missing as untrusted with copy metadata', () => {
    const t = tree({ health: undefined })
    const result = readHealthStatus(t.healthPath, {}, {})
    expect(result).toMatchObject({
      generated_at: null,
      overall: 'grey',
      coverage: null,
      checks: []
    })
    expect(result.copy).toMatchObject({
      ageS: null,
      stale: true,
      legacy: false,
      missing: true,
      hostLabel: null
    })
    t.done()
  })

  it('treats legacy (no host) as untrusted with copy metadata', () => {
    const t = tree({
      health: {
        generated_at: '2026-10-29T12:00:00Z',
        overall: 'green',
        checks: []
      }
    })
    const result = readHealthStatus(t.healthPath, {}, {})
    expect(result.copy).toMatchObject({
      legacy: true,
      missing: false,
      stale: true,
      hostLabel: null
    })
    t.done()
  })

  it('resolves hostLabel via hardware_uuid lookup in registry', () => {
    const t = tree({
      health: {
        host: 'old-name',
        hardware_uuid: 'UUID-999',
        generated_at: '2026-11-10T11:58:00Z',
        tolerance_s: 1200,
        overall: 'green',
        checks: []
      },
      registry: { 'current-id': { label: 'My Machine', hardware_uuid: 'UUID-999' } }
    })
    const result = readHealthStatus(t.healthPath, t.registry, t.machineNames)
    expect(result.copy.hostLabel).toBe('My Machine')
    t.done()
  })

  it('falls back to host field when hardware_uuid is not in registry', () => {
    const t = tree({
      health: {
        host: 'direct-host-name',
        hardware_uuid: 'UNKNOWN',
        generated_at: '2026-11-10T11:58:00Z',
        tolerance_s: 1200,
        overall: 'green',
        checks: []
      },
      registry: {}
    })
    const result = readHealthStatus(t.healthPath, t.registry, {})
    expect(result.copy.hostLabel).toBeNull()
    t.done()
  })
})
