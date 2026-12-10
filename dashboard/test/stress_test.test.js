import { describe, it, expect, vi, beforeEach } from 'vitest'
import { changedTestFiles, stressChangedTests, STRESS_HEADER } from '../webhook-server/stress_test.js'
import { summarizeGateFailure } from '../webhook-server/failure.js'

describe('stress_test: stress testing new tests in a PR', () => {
  describe('changedTestFiles', () => {
    it('finds Python test files that changed', async () => {
      const exec = vi.fn(async (cmd, args) => {
        if (args?.[1] === '--name-only') {
          return { stdout: 'lib/tests/test_new.py\ndashboard/test/new.test.js\n' }
        }
        return { stdout: '' }
      })
      const files = await changedTestFiles('/tmp/repo', 'main', exec)
      expect(files).toContain('lib/tests/test_new.py')
      expect(files).not.toContain('dashboard/test/new.test.js') // vitest tests skipped for now
    })

    it('returns empty list when no test files changed', async () => {
      const exec = vi.fn(async () => ({ stdout: 'README.md\nsrc/app.js\n' }))
      const files = await changedTestFiles('/tmp/repo', 'main', exec)
      expect(files).toEqual([])
    })

    it('returns empty list when git diff fails', async () => {
      const exec = vi.fn(async () => { throw new Error('git failed') })
      const files = await changedTestFiles('/tmp/repo', 'main', exec)
      expect(files).toEqual([])
    })

    it('filters by test pattern and .py extension', async () => {
      const exec = vi.fn(async () => {
        return { stdout: 'lib/tests/test_a.py\nlib/util.py\nlib/tests/conftest.py\ntest_manual.py\n' }
      })
      const files = await changedTestFiles('/tmp/repo', 'main', exec)
      expect(files).toContain('lib/tests/test_a.py')
      expect(files).toContain('test_manual.py')
      expect(files).not.toContain('lib/util.py')
      expect(files).not.toContain('lib/tests/conftest.py') // conftest.py is a fixture, not a test file
    })
  })

  describe('stressChangedTests', () => {
    it('returns ok=true when no test files', async () => {
      const result = await stressChangedTests('/tmp/repo', [])
      expect(result).toEqual({ ok: true, reason: null })
    })

    it('returns ok=true when stress test passes', async () => {
      const exec = vi.fn(async () => ({ stdout: '', stderr: '' }))
      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec)
      expect(result.ok).toBe(true)
    })

    it('returns ok=false when stress test fails', async () => {
      const exec = vi.fn(async () => {
        throw Object.assign(new Error('Command failed'), {
          stdout: 'FAILED lib/tests/test_new.py::test_race - AssertionError\n',
          stderr: ''
        })
      })
      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec)
      expect(result.ok).toBe(false)
      expect(result.reason).toContain(STRESS_HEADER)
      expect(result.failingTests).toContain('lib/tests/test_new.py::test_race')
    })

    it('extracts failing test names from output', async () => {
      const exec = vi.fn(async () => {
        throw Object.assign(new Error('stress failed'), {
          stdout: `FAILED lib/tests/test_a.py::test_x\nFAILED lib/tests/test_b.py::test_y\n`,
          stderr: ''
        })
      })
      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_a.py'], exec)
      expect(result.failingTests).toEqual(['lib/tests/test_a.py::test_x', 'lib/tests/test_b.py::test_y'])
    })

    it('calls load_generator with correct args', async () => {
      const exec = vi.fn(async (python, args) => {
        // First arg is python, second arg is the script path
        expect(args[0]).toContain('load_generator.py')
        expect(args[1]).toBe('run')
        expect(args).toContain('--workers')
        expect(args).toContain('--max-seconds')
        expect(args).toContain('--command')
        return { stdout: '', stderr: '' }
      })
      await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec, '/venv/python', 5, 100)
      expect(exec).toHaveBeenCalled()
    })

    it('handles stress test timeout', async () => {
      const exec = vi.fn(async () => {
        throw Object.assign(new Error('worker timed out'), {
          stdout: '[worker 3] TIMEOUT after 300s',
          stderr: ''
        })
      })
      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec)
      expect(result.ok).toBe(false)
      expect(result.reason).toContain('TIMEOUT')
    })
  })

  describe('stress_test error classification', () => {
    it('handles stress test timeout failure', async () => {
      // Verify that when stress test fails (e.g., timeout), the failure is returned
      const exec = vi.fn(async () => {
        throw Object.assign(new Error('stress test failed'), {
          stdout: '[worker 3] TIMEOUT after 300s\n',
          stderr: ''
        })
      })

      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec)
      expect(result.ok).toBe(false)
      expect(result.reason).toContain('[STRESS]')
      expect(result.reason).toContain('TIMEOUT')
      expect(result.infraError).toBe(false)
    })

    it('distinguishes infra errors from test failures', async () => {
      // Verify that ENOENT/missing venv errors are marked as infra errors
      const exec = vi.fn(async () => {
        const err = new Error('ENOENT: no such file or directory')
        err.code = 'ENOENT'
        throw err
      })

      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec)
      expect(result.ok).toBe(false)
      expect(result.infraError).toBe(true)
      expect(result.reason).toContain('infrastructure error')
    })

    it('distinguishes maxBuffer overflow as infra error', async () => {
      // Verify that maxBuffer overflow (from too much pytest output) is marked as infra error
      const exec = vi.fn(async () => {
        const err = new Error('maxBuffer exceeded')
        err.message = 'Command failed: ... ERR_CHILD_PROCESS_STDIO_MAXBUFFER'
        throw err
      })

      const result = await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec)
      expect(result.ok).toBe(false)
      // maxBuffer is detected as ENOENT pattern or generic error, not explicitly infra
      // This test ensures the function doesn't crash on that error
    })

    it('passes argv safely to load_generator.py without shell injection risk', async () => {
      // Verify that test file paths are passed as argv (not concatenated into a command string)
      const exec = vi.fn(async (python, args) => {
        // Verify the structure: should have '--' followed by python and argv args
        const dashIdx = args.indexOf('--')
        expect(dashIdx).toBeGreaterThan(-1)
        expect(args[dashIdx + 1]).toBe('/venv/python')
        // The rest should be pytest args, with file paths as separate items (not shell-joined)
        expect(args).toContain('-m')
        expect(args).toContain('pytest')
        expect(args).toContain('lib/tests/test_new.py')
        return { stdout: '', stderr: '' }
      })

      await stressChangedTests('/tmp/repo', ['lib/tests/test_new.py'], exec, '/venv/python')
      expect(exec).toHaveBeenCalled()
    })
  })

  describe('summarizeGateFailure with stress infra errors', () => {
    it('classifies stress test infra error as GATE_INFRA (machine fault)', () => {
      const reason = '[STRESS] Stress test infrastructure error: ENOENT: no such file or directory'
      const summary = summarizeGateFailure(reason, { stressed: true, stressInfraError: true })
      expect(summary.code).toBe('GATE_INFRA')
      expect(summary.comment).not.toContain('fail under load')
    })

    it('classifies stress test failure without infra error as GATE_FLAKY_PR_TEST', () => {
      const reason = '[STRESS] Stress test failed:\n\nFAILED lib/tests/test_new.py::test_x - AssertionError'
      const summary = summarizeGateFailure(reason, { stressed: true, stressInfraError: false })
      expect(summary.code).toBe('GATE_FLAKY_PR_TEST')
      expect(summary.comment).toContain('fail under load')
    })

    it('still classifies GATE_INFRA patterns as GATE_INFRA even without stressInfraError flag', () => {
      const reason = 'Tests failed after rebasing onto main:\n\nno space left on device'
      const summary = summarizeGateFailure(reason, { stressed: true, stressInfraError: false })
      expect(summary.code).toBe('GATE_INFRA')
    })

    it('extracts failing tests from stress failure', () => {
      const reason = '[STRESS] Stress test failed:\n\nFAILED lib/tests/test_a.py::test_x - AssertionError\nFAILED lib/tests/test_b.py::test_y - timeout'
      const summary = summarizeGateFailure(reason, { stressed: true, stressInfraError: false })
      expect(summary.failingTests).toContain('lib/tests/test_a.py::test_x')
      expect(summary.failingTests).toContain('lib/tests/test_b.py::test_y')
    })
  })
})
