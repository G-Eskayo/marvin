import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { readHealthStatus, readHealthStatusFresh, HEALTH_STATUS_PATH } from '../electron/main/health.js'

vi.mock('../electron/main/stamped.js', () => ({
  readStamped: vi.fn()
}))

const { readStamped } = await import('../electron/main/stamped.js')

describe('readHealthStatus', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('returns copy metadata when file is missing', () => {
    readStamped.mockReturnValue({
      missing: true,
      host: 'mini',
      ageS: 300,
      stale: false,
      legacy: false,
      toleranceS: 1200,
      value: null
    })

    const result = readHealthStatus()
    expect(result.copy).toBeDefined()
    expect(result.copy.host).toBe('mini')
    expect(result.copy.ageS).toBe(300)
    expect(result.copy.stale).toBe(false)
    expect(result.overall).toBe('grey')
    expect(result.checks).toEqual([])
  })

  it('returns copy metadata with fresh file', () => {
    readStamped.mockReturnValue({
      missing: false,
      host: 'mbp',
      ageS: 45,
      stale: false,
      legacy: false,
      toleranceS: 1200,
      value: {
        generated_at: '2026-12-04T10:00:00Z',
        overall: 'green',
        coverage: { covered: 5, total: 5, fraction: 1, unmonitored_jobs: [] },
        anomaly: null,
        checks: [{ id: 'test:one', label: 'Test Check', severity: 'green', detail: 'All good' }]
      }
    })

    const result = readHealthStatus()
    expect(result.copy).toBeDefined()
    expect(result.copy.ageS).toBe(45)
    expect(result.copy.stale).toBe(false)
    expect(result.overall).toBe('green')
    expect(result.checks).toHaveLength(1)
  })

  it('returns copy metadata with stale file', () => {
    readStamped.mockReturnValue({
      missing: false,
      host: 'mini',
      ageS: 1500,
      stale: true,
      legacy: false,
      toleranceS: 1200,
      value: {
        generated_at: '2026-12-04T09:30:00Z',
        overall: 'yellow',
        coverage: null,
        anomaly: null,
        checks: []
      }
    })

    const result = readHealthStatus()
    expect(result.copy.stale).toBe(true)
    expect(result.copy.ageS).toBe(1500)
  })

  it('handles corrupt file gracefully', () => {
    readStamped.mockReturnValue({
      missing: false,
      host: null,
      ageS: null,
      stale: true,
      legacy: false,
      toleranceS: null,
      value: null
    })

    const result = readHealthStatus()
    expect(result.copy).toBeDefined()
    expect(result.copy.host).toBeNull()
    expect(result.copy.ageS).toBeNull()
  })
})

describe('readHealthStatusFresh', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('returns copy metadata with producer info when peer unreachable', async () => {
    const peers = {
      read: vi.fn().mockResolvedValue({
        missing: true,
        host: null,
        ageS: null,
        stale: true,
        legacy: false,
        toleranceS: 1200,
        from: 'mini',
        producerUnreachable: true,
        value: null
      })
    }

    const result = await readHealthStatusFresh(peers)
    expect(result.copy).toBeDefined()
    expect(result.copy.from).toBe('mini')
    expect(result.copy.producerUnreachable).toBe(true)
    expect(result.overall).toBe('grey')
  })

  it('returns fresh data with peer metadata', async () => {
    const peers = {
      read: vi.fn().mockResolvedValue({
        missing: false,
        host: 'mini',
        ageS: 90,
        stale: false,
        legacy: false,
        toleranceS: 1200,
        from: 'mini',
        producerUnreachable: false,
        value: {
          generated_at: '2026-12-04T10:00:00Z',
          overall: 'green',
          coverage: null,
          anomaly: null,
          checks: []
        }
      })
    }

    const result = await readHealthStatusFresh(peers)
    expect(result.copy.from).toBe('mini')
    expect(result.copy.producerUnreachable).toBe(false)
    expect(result.overall).toBe('green')
  })
})
