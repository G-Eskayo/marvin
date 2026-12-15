import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { EventEmitter } from 'events'
import { createGithubLeaseRef } from '../webhook-server/merge_lease_ref.js'
import { createLeaseStore } from '../webhook-server/merge_lease.js'
import { createMergeLeasedApprover } from '../webhook-server/merge_lease_handler.js'

const REPO = 'G-Eskayo/marvin'

// Small in-memory git/GitHub world: refs are shas, blobs/trees/commits are stored.
// Implements ls-remote, cat-file, hash-object, mktree, push with --force-with-lease.
function world() {
  const refs = new Map() // ref name -> sha
  const objects = new Map() // sha -> { type, content }
  let nextId = 0
  const mk = (type, content) => {
    const sha = `sha${++nextId}`
    objects.set(sha, { type, content })
    return sha
  }

  // Fake spawn for hash-object: simulates the real spawn+pipe behavior
  const fakeSpawn = (cmd, args, opts = {}) => {
    if (cmd !== 'git' || args[0] !== 'hash-object') {
      throw new Error(`fakeSpawn: unexpected command ${cmd}`)
    }

    const tIdx = args.indexOf('-t')
    const isCommit = tIdx >= 0 && args[tIdx + 1] === 'commit'

    const emitter = new EventEmitter()
    let inputBuffer = ''

    const stdin = {
      write(data) { inputBuffer += data },
      end() {
        // Process the hash-object command asynchronously
        setImmediate(() => {
          if (!inputBuffer) {
            emitter.emit('close', 1) // failure
            return
          }
          const sha = mk(isCommit ? 'commit' : 'blob', inputBuffer)
          emitter.stdout.emit('data', `${sha}\n`)
          emitter.emit('close', 0)
        })
      }
    }

    emitter.stdout = new EventEmitter()
    emitter.stderr = new EventEmitter()
    emitter.stdin = stdin

    return emitter
  }

  // Git plumbing commands, answering like the real thing.
  const fakeExec = vi.fn(async (cmd, args, opts = {}) => {
    if (cmd === 'git' && args[0] === 'ls-remote' && args[1] === 'origin') {
      const refName = args[2]
      const sha = refs.get(refName)
      if (!sha) return { stdout: '' }
      return { stdout: `${sha}\t${refName}\n` }
    }
    if (cmd === 'git' && args[0] === 'fetch' && args[1] === 'origin') {
      // fetch origin <ref>:refs/remotes/origin/<ref>
      // Just make the ref available locally (simulate successful fetch)
      return { stdout: '' }
    }
    if (cmd === 'git' && args[0] === 'cat-file' && args[1] === 'blob') {
      const ref = args[2]
      // Real git: only accepts direct sha or branch name (from current refs),
      // NOT origin/<ref> format
      if (!objects.has(ref)) {
        const e = new Error('not a valid object name')
        e.code = 128
        throw e
      }
      const obj = objects.get(ref)
      if (!obj || obj.type !== 'blob') {
        const e = new Error('not a blob')
        e.code = 128
        throw e
      }
      return { stdout: obj.content }
    }
    if (cmd === 'git' && args[0] === 'hash-object') {
      // Real git: hash-object with --stdin reads from stdin, not opts.input
      // For the fake, opts.input is provided by spawn+pipe simulation
      const tIdx = args.indexOf('-t')
      const isCommit = tIdx >= 0 && args[tIdx + 1] === 'commit'
      const content = opts.input
      if (!content) {
        const e = new Error('hash-object requires input')
        e.code = 1
        throw e
      }
      if (isCommit) {
        const sha = mk('commit', content)
        return { stdout: `${sha}\n` }
      } else {
        const sha = mk('blob', content)
        return { stdout: `${sha}\n` }
      }
    }
    if (cmd === 'git' && args[0] === 'mktree') {
      const treeData = opts.input
      const sha = mk('tree', treeData)
      return { stdout: `${sha}\n` }
    }
    if (cmd === 'git' && args[0] === 'push') {
      const origin = args[1]
      const refSpec = args[2] // e.g., "sha:refs/marvin/merge-lease"
      const leaseArg = args.find((a) => a.startsWith('--force-with-lease='))
      if (!leaseArg) {
        throw new Error('push requires --force-with-lease')
      }
      const leaseValue = leaseArg.split('=')[1]
      const [refName, expectedSha] = leaseValue.split(':')
      const [commitSha, pushRefName] = refSpec.split(':')
      const currentSha = refs.get(pushRefName)
      // CAS check: normalize both sides to handle empty string and zero sha
      const ZERO_SHA = '0000000000000000000000000000000000000000'
      const normalize = (sha) => (!sha ? ZERO_SHA : sha)
      const casMatch = normalize(currentSha) === normalize(expectedSha)
      if (!casMatch) {
        const e = new Error(`rejected: failed to push some refs to 'origin'`)
        e.code = 1
        throw e
      }
      refs.set(pushRefName, commitSha)
      return { stdout: 'Everything up-to-date\n' }
    }
    throw new Error(`unexpected ${cmd} ${args.join(' ')}`)
  })

  return { fakeExec, fakeSpawn, refs, objects, mk }
}

describe('merge lease GitHub ref (CAS authority)', () => {
  it('read returns null when the ref does not exist', async () => {
    const w = world()
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })
    const result = await lease.read()
    expect(result).toBeNull()
  })

  it('read returns the holder, since, and version from an existing ref', async () => {
    const w = world()
    const content = JSON.stringify({ holder: 'mac-mini-1', since: 123456, version: 1 })
    const blobSha = w.mk('blob', content)
    w.refs.set('refs/marvin/merge-lease', blobSha)
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })
    const result = await lease.read()
    expect(result).toEqual({ holder: 'mac-mini-1', since: 123456, version: 1, sha: blobSha })
  })

  it('read returns null for malformed ref content (not valid JSON)', async () => {
    const w = world()
    const blobSha = w.mk('blob', 'not json')
    w.refs.set('refs/marvin/merge-lease', blobSha)
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })
    const result = await lease.read()
    expect(result).toBeNull()
  })

  it('casClaim with no prior ref (expectedSha empty) creates the ref', async () => {
    const w = world()
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })
    const result = await lease.casClaim('mac-mini-1', {}, '')
    expect(result.ok).toBe(true)
    expect(result.sha).toBeDefined()
    // verify the ref was set
    const read = await lease.read()
    expect(read.holder).toBe('mac-mini-1')
  })

  it('casClaim with matching expectedSha succeeds', async () => {
    const w = world()
    const content = JSON.stringify({ holder: 'mac-mini-1', since: 123456, version: 1 })
    const blobSha = w.mk('blob', content)
    w.refs.set('refs/marvin/merge-lease', blobSha)
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })
    const result = await lease.casClaim('macbook-pro-1', {}, blobSha)
    expect(result.ok).toBe(true)
    // verify the ref now points to the new commit
    const read = await lease.read()
    expect(read.holder).toBe('macbook-pro-1')
  })

  it('casClaim with non-matching expectedSha fails (concurrent claim)', async () => {
    const w = world()
    const content = JSON.stringify({ holder: 'mac-mini-1', since: 123456, version: 1 })
    const blobSha = w.mk('blob', content)
    w.refs.set('refs/marvin/merge-lease', blobSha)
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })
    // try to claim with the wrong expectedSha
    const result = await lease.casClaim('macbook-pro-1', {}, 'wrong-sha')
    expect(result.ok).toBe(false)
    expect(result.reason).toContain('CAS mismatch')
    // verify the ref still points to the original holder
    const read = await lease.read()
    expect(read.holder).toBe('mac-mini-1')
  })

  it('two concurrent claims racing for the ref: only one wins via CAS', async () => {
    const w = world()
    const content = JSON.stringify({ holder: null, since: 0, version: 0 })
    const blobSha = w.mk('blob', content)
    w.refs.set('refs/marvin/merge-lease', blobSha)
    const lease = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })

    // simulate two machines both trying to claim with the same expectedSha
    const result1 = await lease.casClaim('mac-mini-1', {}, blobSha)
    const result2 = await lease.casClaim('macbook-pro-1', {}, blobSha) // this will fail (CAS mismatch)

    expect(result1.ok).toBe(true)
    expect(result2.ok).toBe(false)
    // only the winner holds the ref
    const read = await lease.read()
    expect(read.holder).toBe('mac-mini-1')
  })
})

describe('merge lease handler with GitHub ref authority', () => {
  let tempDir

  beforeEach(() => {
    tempDir = mkdtempSync(path.join(tmpdir(), 'merge-lease-'))
  })

  afterEach(() => {
    rmSync(tempDir, { recursive: true, force: true })
  })

  it('decideApproval: refuses approval on non-network probe errors', async () => {
    const w = world()
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)

    // Set up: another machine holding the lease
    store.claim('macbook-pro-1', { reason: 'test' })

    // probe fails with non-network error
    const probe = vi.fn(async () => ({ ok: false, unreachable: false }))

    const approver = createMergeLeasedApprover({
      store,
      githubRef: null,
      machineId: 'mac-mini-1',
      probe,
      getHostUrl: () => 'http://localhost:3000',
      health: () => ({ diskOk: true, memoryOk: true })
    })

    const result = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/1')
    expect(result.action).toBe('refuse')
  })

  it('decideApproval: forwards to holder when no local holder but GitHub ref shows fresh holder', async () => {
    const w = world()
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)

    // Local store has no holder
    // But GitHub ref shows macbook-pro-1 is the fresh holder
    const content = JSON.stringify({ holder: 'macbook-pro-1', since: Date.now() - 10000, version: 1 })
    const blobSha = w.mk('blob', content)
    w.refs.set('refs/marvin/merge-lease', blobSha)

    const githubRef = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })

    const approver = createMergeLeasedApprover({
      store,
      githubRef,
      machineId: 'mac-mini-1',
      getHostUrl: (id) => `http://${id}.local:3000`,
      health: () => ({ diskOk: true, memoryOk: true })
    })

    const result = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/1')
    expect(result.action).toBe('forward')
    expect(result.url).toContain('macbook-pro-1')
  })

  it('decideApproval: detects split-brain when holder claims but GitHub ref shows different holder', async () => {
    const w = world()
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)

    // Local: mac-mini-1 thinks it holds the lease
    store.claim('mac-mini-1', { reason: 'test' })

    // But GitHub ref shows macbook-pro-1 took it over
    const content = JSON.stringify({ holder: 'macbook-pro-1', since: Date.now() - 10000, version: 2 })
    const blobSha = w.mk('blob', content)
    w.refs.set('refs/marvin/merge-lease', blobSha)

    const githubRef = createGithubLeaseRef({ exec: w.fakeExec, spawn: w.fakeSpawn, repoPath: '/repo' })

    const approver = createMergeLeasedApprover({
      store,
      githubRef,
      machineId: 'mac-mini-1',
      health: () => ({ diskOk: true, memoryOk: true })
    })

    const result = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/1')
    expect(result.action).toBe('refuse')
    expect(result.reason).toContain('taken over on GitHub')
  })

  it('pull-only machine (mac-mini-2012) is refused from claiming', async () => {
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)

    const approver = createMergeLeasedApprover({
      store,
      githubRef: null,
      machineId: 'mac-mini-2012',
      health: () => ({ diskOk: true, memoryOk: true })
    })

    const result = await approver.decideApproval('https://github.com/G-Eskayo/marvin/pull/1')
    expect(result.action).toBe('refuse')
  })

  it('unhealthy holder releases lease on renew', async () => {
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)
    store.claim('mac-mini-1', { reason: 'test' })

    const approver = createMergeLeasedApprover({
      store,
      githubRef: null,
      machineId: 'mac-mini-1',
      health: () => ({ diskOk: false, memoryOk: true }) // unhealthy
    })

    const result = await approver.renew()
    expect(result.ok).toBe(false)
  })

  it('onClaimLease: calls resume() when in-flight URL is provided', async () => {
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)
    store.claim('mac-mini-1', { reason: 'test' })

    const queueStore = {
      replace: vi.fn(),
      resume: vi.fn()
    }
    const notify = vi.fn()

    const approver = createMergeLeasedApprover({
      store,
      githubRef: null,
      queueStore,
      machineId: 'mac-mini-1',
      notify
    })

    const mirrorQueue = { items: [], holder: 'macbook-pro-1' }
    const inflightUrl = 'https://github.com/G-Eskayo/marvin/pull/5'

    await approver.onClaimLease('G-Eskayo/marvin', mirrorQueue, inflightUrl)

    expect(queueStore.replace).toHaveBeenCalledWith('G-Eskayo/marvin', mirrorQueue)
    expect(queueStore.resume).toHaveBeenCalledWith('G-Eskayo/marvin', inflightUrl)
  })

  it('onClaimLease: notifies when holder changes', async () => {
    const file = path.join(tempDir, 'lease.json')
    const store = createLeaseStore(file)
    store.claim('mac-mini-1', { reason: 'test' })

    const queueStore = {
      replace: vi.fn(),
      resume: vi.fn()
    }
    const notify = vi.fn()

    const approver = createMergeLeasedApprover({
      store,
      githubRef: null,
      queueStore,
      machineId: 'mac-mini-1',
      notify
    })

    const mirrorQueue = { items: [], holder: 'macbook-pro-1' }
    await approver.onClaimLease('G-Eskayo/marvin', mirrorQueue)

    expect(notify).toHaveBeenCalled()
    expect(notify.mock.calls[0][0]).toContain('Merge now running')
  })
})
