import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { spawnSync } from 'child_process'
import { mkdtempSync, writeFileSync, readFileSync, rmSync, mkdirSync, statSync, existsSync } from 'fs'
import path from 'path'
import os from 'os'
import { fileURLToPath } from 'url'

// setup_github_funnel.sh, run for real (#1572 review: the old tests never ran it) against stub tailscale/jq/openssl
// on PATH and a throwaway HOME. The tailscale stub logs every call, so the funnel mount is checked as configured.
const SCRIPT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../webhook-server/scripts/setup_github_funnel.sh')

describe('setup_github_funnel.sh', () => {
  let home, stubs, log
  const run = (env = {}) => spawnSync('bash', [SCRIPT], {
    env: { PATH: `${stubs}:/usr/bin:/bin`, HOME: home, ...env }, encoding: 'utf8', timeout: 20_000
  })
  const calls = () => (existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n') : [])
  const secretFile = () => path.join(home, '.claude', '.github-webhook-secret')

  beforeEach(() => {
    home = mkdtempSync(path.join(os.tmpdir(), 'funnel-home-'))
    stubs = mkdtempSync(path.join(os.tmpdir(), 'funnel-stubs-'))
    log = path.join(stubs, 'tailscale.log')
    writeFileSync(path.join(stubs, 'tailscale'), `#!/bin/bash\necho "$*" >> "${log}"\nif [ "$1" = status ]; then echo '{"Self":{"DNSName":"'"\${DNS-mini.example.ts.net.}"'"}}'; fi\n`, { mode: 0o755 })
    writeFileSync(path.join(stubs, 'jq'), '#!/bin/bash\nsed -n \'s/.*"DNSName":"\\([^"]*\\)".*/\\1/p\'\n', { mode: 0o755 })
    writeFileSync(path.join(stubs, 'openssl'), '#!/bin/bash\necho 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n', { mode: 0o755 })
  })

  afterEach(() => {
    rmSync(home, { recursive: true, force: true })
    rmSync(stubs, { recursive: true, force: true })
  })

  it('no secret yet: generates one, mode 0600, and prints the payload URL without the trailing dot', () => {
    const r = run()
    expect(r.status).toBe(0)
    expect(readFileSync(secretFile(), 'utf8').trim()).toBe('0123456789abcdef'.repeat(4))
    expect(statSync(secretFile()).mode & 0o777).toBe(0o600)
    expect(r.stdout).toContain('Payload URL: https://mini.example.ts.net/github-webhook')
  })

  it('an existing secret is kept, not regenerated', () => {
    mkdirSync(path.join(home, '.claude'), { recursive: true })
    writeFileSync(secretFile(), 'existing-secret\n', { mode: 0o600 })
    const r = run()
    expect(r.status).toBe(0)
    expect(readFileSync(secretFile(), 'utf8')).toBe('existing-secret\n')
    expect(r.stdout).toContain('Using existing secret')
  })

  it('mounts only /github-webhook, proxied to the same path on the webhook server (Funnel strips the mount)', () => {
    run()
    const mounts = calls().filter((c) => c.includes('--set-path'))
    expect(mounts).toEqual(['funnel --bg --set-path /github-webhook http://127.0.0.1:7878/github-webhook'])
    expect(calls().some((c) => c.includes('relay') || c.includes('/approve'))).toBe(false)
  })

  it('Tailscale not running (no DNS name): exits non-zero and configures nothing', () => {
    const r = run({ DNS: '' })
    expect(r.status).not.toBe(0)
    expect(r.stderr).toContain('Could not get Tailscale DNS name')
    expect(calls().some((c) => c.startsWith('funnel'))).toBe(false)
  })
})
