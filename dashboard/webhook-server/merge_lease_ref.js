import { execFile, spawn } from 'child_process'
import { promisify } from 'util'

const execFileAsync = promisify(execFile)

// GitHub ref-based compare-and-swap for the merge lease authority.
// The lease lives on GitHub as a commit at refs/marvin/merge-lease, containing a JSON blob.
// This is the authority read by both Macs at the moment of claiming, preventing split-brain.
//
// Shape of the ref's blob: { holder: string, since: number (ms), version: number }
//
// CAS semantics: a push with --force-with-lease=refs/marvin/merge-lease:expectedSha only succeeds
// if the ref's current sha matches expectedSha (or the ref doesn't exist and expectedSha is empty).
// On mismatch, the push is rejected and we return { ok: false, reason }.

export function createGithubLeaseRef({
  exec = execFileAsync,
  spawn: spawnFn = spawn,
  repoPath,
  ref = 'refs/marvin/merge-lease',
  log = () => {}
} = {}) {
  const repo = repoPath

  // Read the current lease ref from GitHub. Returns { holder, since, version, sha } or null if the ref doesn't exist.
  async function read() {
    try {
      // ls-remote to get the ref's current sha
      const lsResult = await exec('git', ['ls-remote', 'origin', ref], { cwd: repo })
      if (!lsResult.stdout.trim()) {
        return null // ref doesn't exist
      }
      const sha = lsResult.stdout.trim().split(/\s+/)[0]

      // fetch the ref first so it's available locally
      await exec('git', ['fetch', 'origin', `${ref}:refs/remotes/origin/${ref}`], { cwd: repo })

      // cat-file blob to get the content (use the sha, not origin/<ref>)
      const catResult = await exec('git', ['cat-file', 'blob', sha], { cwd: repo })
      if (!catResult.stdout) {
        return null
      }

      try {
        const lease = JSON.parse(catResult.stdout)
        if (lease && typeof lease === 'object') {
          return {
            holder: lease.holder || null,
            since: lease.since || 0,
            version: lease.version || 0,
            sha
          }
        }
      } catch {
        // malformed ref content, treat as "no holder"
        return null
      }
    } catch (e) {
      // ref unreachable or error reading, treat as "no holder"
      if (e.code !== 1 && !e.message.includes('not a valid object name')) {
        log(`[merge-lease-ref] read error: ${e.message}`)
      }
      return null
    }
  }

  // Compare-and-swap claim. Create a new blob with lease data and push it to the ref with
  // --force-with-lease to ensure the ref still matches expectedSha.
  // Returns { ok: true, sha: newSha } or { ok: false, reason: string }
  async function casClaim(ownerId, payload, expectedSha) {
    try {
      // Build a new blob with the payload (JSON), incrementing version first, then spreading payload
      const nextVersion = (payload?.version || 0) + 1
      const blobData = JSON.stringify({ holder: ownerId, since: Date.now(), version: nextVersion, ...payload })

      // hash-object with stdin: promisify(execFile) doesn't handle opts.input properly.
      // Spawn and pipe the data directly to stdin instead.
      const blobSha = await new Promise((resolve, reject) => {
        const child = spawnFn('git', ['hash-object', '-w', '--stdin'], { cwd: repo })
        let stdout = ''
        let stderr = ''
        child.stdout.on('data', (d) => { stdout += d })
        child.stderr.on('data', (d) => { stderr += d })
        child.on('close', (code) => {
          if (code === 0) {
            resolve(stdout.trim())
          } else {
            reject(new Error(`hash-object failed: ${stderr}`))
          }
        })
        child.stdin.write(blobData)
        child.stdin.end()
      })

      // Attempt the CAS push: fail if the ref doesn't match expectedSha
      const pushExpect = expectedSha || '0000000000000000000000000000000000000000'
      try {
        await exec('git', ['push', 'origin', `${blobSha}:${ref}`, `--force-with-lease=${ref}:${pushExpect}`], { cwd: repo })
        return { ok: true, sha: blobSha }
      } catch (e) {
        if (e.message.includes('failed to push') || e.message.includes('rejected')) {
          return { ok: false, reason: 'CAS mismatch: ref sha changed concurrently' }
        }
        throw e
      }
    } catch (e) {
      log(`[merge-lease-ref] casClaim error: ${e.message}`)
      return { ok: false, reason: `claim failed: ${e.message}` }
    }
  }

  return {
    read,
    casClaim
  }
}
