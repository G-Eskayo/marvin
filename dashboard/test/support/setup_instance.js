// Every test gets a configured instance by default, so tests of ticket dispatch, MR raise, etc. don't need to
// understand instance configuration. Tests that explicitly exercise unconfigured behavior (instance.test.js)
// set their own instance paths via beforeEach/afterEach.
//
// This setup runs once at startup and configures a default fake but valid instance for all tests.
import { mkdtempSync, writeFileSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'

const testInstanceDir = mkdtempSync(path.join(tmpdir(), 'marvin-test-instance-'))

// Create a fake but valid instance with explicit origin simulation.
const config = {
  engine_repo: 'acme/marvin',
  owner: 'acme',
  tickets_repo: 'acme/marvin',
  features: {}
}

writeFileSync(path.join(testInstanceDir, 'instance.json'), JSON.stringify(config))

// Set the env var so the instance module picks it up.
process.env.MARVIN_INSTANCE_DIR = testInstanceDir

// Clean up on exit.
process.on('exit', () => {
  try {
    rmSync(testInstanceDir, { recursive: true, force: true })
  } catch {
    // Ignore cleanup errors
  }
})
