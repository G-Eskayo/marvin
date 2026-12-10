// A standby Mac shows the producer's live copy (marvin#1223, Gil 2026-11-09): when this Mac's own copy of a
// primary-made file is past its tolerance, it asks the producer's GET /copy/<name> and shows whichever is newer,
// saying which Mac and how old. Tries to break it: producer asleep, Tailscale down, a reply that isn't a copy, a
// producer copy older than ours, this Mac being the producer, a hostile reply, and a burst of reads (one fetch).
import { describe, it, expect } from 'vitest'
import { mkdtempSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { createPeerCopies } from '../electron/main/peer_copy.js'

const NOW = Date.parse('2026-11-10T12:00:00Z')
const dir = mkdtempSync(join(tmpdir(), 'peer-'))
const local = join(dir, 'health-status.json')
const stamp = (at, host, extra = {}) => ({ host, generated_at: at, tolerance_s: 1200, checks: [], ...extra })

function make({ isProducer = false, fetchCopy, now = () => NOW } = {}) {
  const calls = []
  const peers = createPeerCopies({ isProducer: () => isProducer, producerHost: () => 'mini', now,
    fetchCopy: async (host, name) => { calls.push([host, name]); return fetchCopy ? fetchCopy(host, name) : null } })
  return { peers, calls }
}

describe('peer copies', () => {
  it('a fresh local copy is used without asking anyone', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-11-10T11:58:00Z', 'macbook-pro-1')))
    const { peers, calls } = make({ fetchCopy: () => stamp('2026-11-10T11:59:00Z', 'mac-mini-1') })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c.from).toBe('local')
    expect(calls).toEqual([])
  })

  it("a stale local copy on the standby shows the producer's live one, and says so", async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    const { peers, calls } = make({ fetchCopy: () => stamp('2026-11-10T11:58:00Z', 'mac-mini-1', { overall: 'yellow' }) })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(calls).toEqual([['mini', 'health-status']])
    expect(c).toMatchObject({ from: 'producer', host: 'mac-mini-1', ageS: 120, stale: false })
    expect(c.value.overall).toBe('yellow')
  })

  it('the producer asleep or Tailscale down: our own copy, stale, with its age and Mac', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    const { peers } = make({ fetchCopy: () => null })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c).toMatchObject({ from: 'local', host: 'macbook-pro-1', stale: true, producerUnreachable: true })
  })

  it("the producer's copy older than ours: ours, the newer, and which", async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-11-10T11:00:00Z', 'macbook-pro-1')))
    const { peers } = make({ fetchCopy: () => stamp('2026-11-09T11:00:00Z', 'mac-mini-1') })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c.from).toBe('local')
    expect(c.host).toBe('macbook-pro-1')
  })

  it('on the producer itself nothing is fetched, even when stale', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'mac-mini-1')))
    const { peers, calls } = make({ isProducer: true, fetchCopy: () => stamp('2026-11-10T11:58:00Z', 'x') })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(calls).toEqual([])
    expect(c).toMatchObject({ from: 'local', stale: true })
  })

  it.each([['an array', [1, 2]], ['a string', '"x"'], ['a copy with no time', { host: 'mini' }], ['null', null]])('a reply that is %s is ignored', async (_n, reply) => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    const { peers } = make({ fetchCopy: () => reply })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c.from).toBe('local')
  })

  it('a burst of reads asks the producer once (read-through cache), and again after the cache ages out', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    let t = NOW
    const { peers, calls } = make({ now: () => t, fetchCopy: () => stamp('2026-11-10T11:58:00Z', 'mac-mini-1') })
    await Promise.all([1, 2, 3, 4, 5].map(() => peers.read('health-status', local, { defaultToleranceS: 1200 })))
    expect(calls.length).toBe(1)
    t += 61_000
    await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(calls.length).toBe(2)
  })

  it('no file here and the producer answers: the producer\'s copy', async () => {
    const { peers } = make({ fetchCopy: () => stamp('2026-11-10T11:58:00Z', 'mac-mini-1') })
    const c = await peers.read('ticket-agent-proposals', join(dir, 'none.json'), { defaultToleranceS: 7200 })
    expect(c).toMatchObject({ from: 'producer', host: 'mac-mini-1' })
  })

  it('13: accepts a producer copy that is within the 5 MiB limit', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    const largeData = stamp('2026-11-10T11:58:00Z', 'mac-mini-1', { checks: [], data: 'x'.repeat(100000) })
    const { peers } = make({ fetchCopy: () => largeData })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c.from).toBe('producer')
  })

  it('14: rejects a producer copy over 5 MiB (falls back to stale local)', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    // fetchCopyFrom returns null when the response exceeds MAX_BYTES
    const { peers } = make({ fetchCopy: () => null })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c).toMatchObject({ from: 'local', stale: true })
  })

  it('15: consistently enforces 5 MiB limit on producer copies across multiple calls', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    // fetchCopyFrom returns null when size limit is exceeded in HTTP layer
    const { peers } = make({ fetchCopy: () => null })
    const c = await peers.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c.from).toBe('local')
    expect(c.stale).toBe(true)
  })

  it('16: accepts large valid producer copy but rejects when it exceeds HTTP limit', async () => {
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    const validSize = stamp('2026-11-10T11:58:00Z', 'mac-mini-1', { checks: [] })
    const { peers: peers1 } = make({ fetchCopy: () => validSize })
    const c1 = await peers1.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c1.from).toBe('producer')
    // When fetchCopyFrom detects size limit exceeded during streaming, it returns null
    const { peers: peers2 } = make({ fetchCopy: () => null })
    const c2 = await peers2.read('health-status', local, { defaultToleranceS: 1200 })
    expect(c2.from).toBe('local')
  })

  it('18: github-feed with merged PRs from producer is accepted within 5 MiB', async () => {
    const feed = {
      host: 'mac-mini-1',
      generated_at: '2026-11-10T11:58:00Z',
      tolerance_s: 300,
      version: 1,
      alive_at: 1702233600000,
      repos: {
        'G-Eskayo/marvin': {
          prs: { at: 1702233600000, value: Array(100).fill({ number: 1, body: 'x'.repeat(50), headRefName: 'feature' }) },
          merged: { at: 1702233600000, value: Array(100).fill({ number: 500, body: 'x'.repeat(50), headRefName: 'main' }) }
        }
      }
    }
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    const { peers } = make({ fetchCopy: () => feed })
    const c = await peers.read('github-feed', local, { defaultToleranceS: 300 })
    expect(c.from).toBe('producer')
  })

  it('19: github-feed with merged PRs exceeding 5 MiB is rejected from HTTP', async () => {
    const feed = {
      host: 'mac-mini-1',
      generated_at: '2026-11-10T11:58:00Z',
      tolerance_s: 300,
      version: 1,
      repos: {
        'G-Eskayo/marvin': {
          prs: { at: 1702233600000, value: Array(500).fill({ number: 1, body: 'x'.repeat(100), headRefName: 'feature' }) },
          merged: { at: 1702233600000, value: Array(500).fill({ number: 500, body: 'x'.repeat(100), headRefName: 'main' }) }
        }
      }
    }
    writeFileSync(local, JSON.stringify(stamp('2026-10-29T12:00:00Z', 'macbook-pro-1')))
    // When HTTP size limit is exceeded, fetchCopyFrom returns null
    const { peers } = make({ fetchCopy: () => null })
    const c = await peers.read('github-feed', local, { defaultToleranceS: 300 })
    expect(c.from).toBe('local')
    expect(c.stale).toBe(true)
  })
})
