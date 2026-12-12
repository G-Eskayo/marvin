// Every test must have a configured instance (ADR 0071, step 3). The real ~/.agents/instance may be blank or
// misconfigured on CI or a friend's machine. Skip this inside instance.test.js itself, which manages its own
// per-test instance state via at(). With this, a test like test_activity.test.js::should fetch boards gets
// a pre-configured fake without any special setup, and no test ever silently falls back to the real instance.
import { mkdtempSync, writeFileSync, rmSync } from 'fs'
import os from 'os'
import path from 'path'
import { beforeEach, afterEach } from 'vitest'
import * as instance from '../../electron/main/instance.js'

let tempDirs = []

beforeEach((context) => {
  // Skip for instance.test.js which manages its own state
  if (context.file?.name.includes('instance.test.js')) {
    return
  }

  const tempInstanceDir = mkdtempSync(path.join(os.tmpdir(), 'marvin-test-instance-'))
  const tempEngineDir = mkdtempSync(path.join(os.tmpdir(), 'marvin-test-engine-'))
  tempDirs.push(tempInstanceDir, tempEngineDir)

  // Write a temp instance.json with a configured fake instance.
  writeFileSync(
    path.join(tempInstanceDir, 'instance.json'),
    JSON.stringify({
      owner: 'test-owner',
      tickets_repo: 'test-owner/marvin'
    })
  )

  process.env.MARVIN_INSTANCE_DIR = tempInstanceDir
  process.env.MARVIN_ENGINE_DIR = tempEngineDir
  instance.reset()
})

afterEach(() => {
  // Clean up temp directories
  for (const dir of tempDirs) {
    try { rmSync(dir, { recursive: true, force: true }) } catch {}
  }
  tempDirs = []
})
