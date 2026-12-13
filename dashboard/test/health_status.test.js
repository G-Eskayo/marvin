import { describe, it, expect } from 'vitest'
import { mkdtempSync, writeFileSync, rmSync, mkdirSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { readHealthStatus, readHealthStatusFresh } from '../electron/main/health.js'

const NOW = new Date('2026-11-10T12:00:00Z').getTime()
const minutesAgo = (m) => new Date(NOW - m * 60_000).toISOString()

describe('readHealthStatus (tests 2–12)', () => {
  it('test 2: missing health file → copy.host null, copy.legacy false, copy.hostLabel null', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const result = readHealthStatus(p, { registry: {}, now: NOW })
    expect(result.overall).toBe('grey')
    expect(result.copy.host).toBeNull()
    expect(result.copy.legacy).toBe(false)
    expect(result.copy.hostLabel).toBeNull()
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 3: valid stamped file → copy.host, copy.ageS, copy.stale, copy.legacy all correct', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const data = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: minutesAgo(5),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    writeFileSync(p, JSON.stringify(data))
    const result = readHealthStatus(p, { registry: {}, now: NOW })
    expect(result.overall).toBe('green')
    expect(result.copy.host).toBe('mac-mini-1')
    expect(result.copy.legacy).toBe(false)
    expect(result.copy.ageS).toBe(300)
    expect(result.copy.stale).toBe(false)
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 4: legacy file (no host) with valid overall → status.overall is grey, copy.legacy true', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const data = {
      generated_at: minutesAgo(5),
      overall: 'green',
      checks: [{ id: 'x', label: 'x', severity: 'green' }],
      tolerance_s: 1200
    }
    writeFileSync(p, JSON.stringify(data))
    const result = readHealthStatus(p, { registry: {}, now: NOW })
    expect(result.overall).toBe('grey')
    expect(result.copy.legacy).toBe(true)
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 5: hostLabel resolves via hardware_uuid after a rename', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const data = {
      host: 'old-name',
      hardware_uuid: 'U-MINI',
      generated_at: minutesAgo(5),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    const registry = {
      'mac-mini-1': { hardware_uuid: 'U-MINI', display_name: 'Mac mini' }
    }
    writeFileSync(p, JSON.stringify(data))
    const result = readHealthStatus(p, { registry, now: NOW })
    expect(result.copy.hostLabel).toBe('Mac mini')
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 6: registry read throws or returns non-object → readHealthStatus does not throw, hostLabel null', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const data = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: minutesAgo(5),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    writeFileSync(p, JSON.stringify(data))
    const result = readHealthStatus(p, { registry: null, now: NOW })
    expect(result.copy.host).toBe('mac-mini-1')
    expect(result.copy.hostLabel).toBeNull()
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 7: future generated_at → ageS is 0, never negative', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const future = new Date(NOW + 60_000).toISOString()
    const data = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: future,
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    writeFileSync(p, JSON.stringify(data))
    const result = readHealthStatus(p, { registry: {}, now: NOW })
    expect(result.copy.ageS).toBe(0)
    expect(result.copy.stale).toBe(false)
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 8: exactly at tolerance is not stale; one second past is stale', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p1 = path.join(dir, 'health-at-tolerance.json')
    const data1 = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: new Date(NOW - 1200 * 1000).toISOString(),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    writeFileSync(p1, JSON.stringify(data1))
    const result1 = readHealthStatus(p1, { registry: {}, now: NOW })
    expect(result1.copy.stale).toBe(false)

    const p2 = path.join(dir, 'health-past-tolerance.json')
    const data2 = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: new Date(NOW - (1200 + 1) * 1000).toISOString(),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    writeFileSync(p2, JSON.stringify(data2))
    const result2 = readHealthStatus(p2, { registry: {}, now: NOW })
    expect(result2.copy.stale).toBe(true)

    rmSync(dir, { recursive: true, force: true })
  })

  it('test 9: readHealthStatusFresh with producer unreachable → copy.producerUnreachable true', async () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const data = {
      host: 'mac-mini-1',
      hardware_uuid: 'U-MINI',
      generated_at: minutesAgo(5),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    writeFileSync(p, JSON.stringify(data))
    const peers = {
      async read(topic, path, opts) {
        if (topic === 'health-status') {
          return { host: 'mac-mini-1', ageS: 300, stale: false, legacy: false, missing: false, toleranceS: 1200, from: 'stale', producerUnreachable: true }
        }
      }
    }
    const result = await readHealthStatusFresh(peers, p, { registry: {}, now: NOW })
    expect(result.copy.producerUnreachable).toBe(true)
    expect(result.copy.host).toBe('mac-mini-1')
    expect(result.copy.ageS).toBe(300)
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 10: readHealthStatusFresh with peer reachable → copy.from peer and hostLabel resolves', async () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    const data = {
      host: 'old-name',
      hardware_uuid: 'U-MINI',
      generated_at: minutesAgo(5),
      overall: 'green',
      checks: [],
      tolerance_s: 1200
    }
    const registry = {
      'mac-mini-1': { hardware_uuid: 'U-MINI', display_name: 'Mac mini' }
    }
    writeFileSync(p, JSON.stringify(data))
    const peers = {
      async read(topic, path, opts) {
        if (topic === 'health-status') {
          return { host: 'old-name', ageS: 60, stale: false, legacy: false, missing: false, hardware_uuid: 'U-MINI', toleranceS: 1200, from: 'peer', producerUnreachable: false }
        }
      }
    }
    const result = await readHealthStatusFresh(peers, p, { registry, now: NOW })
    expect(result.copy.from).toBe('peer')
    expect(result.copy.hostLabel).toBe('Mac mini')
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 11: corrupt/half-written JSON → status.overall grey, no throw', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    writeFileSync(p, '{incomplete')
    const result = readHealthStatus(p, { registry: {}, now: NOW })
    expect(result.overall).toBe('grey')
    expect(result.copy.legacy).toBe(false)
    rmSync(dir, { recursive: true, force: true })
  })

  it('test 12: unreadable file (permission/dir error) → missing true outcome, no throw', () => {
    const dir = mkdtempSync(path.join(tmpdir(), 'health-'))
    const p = path.join(dir, 'health-status.json')
    mkdirSync(p) // create as a directory to make it unreadable as JSON
    const result = readHealthStatus(p, { registry: {}, now: NOW })
    expect(result.overall).toBe('grey')
    expect(result.copy.legacy).toBe(false)
    rmSync(dir, { recursive: true, force: true })
  })
})
