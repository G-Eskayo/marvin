import { describe, it, expect, vi, beforeEach } from 'vitest'
import { EventEmitter } from 'node:events'
import net from 'node:net'
import { captureViaCdp, freePort, skipBootSequence } from '../src/lib/cdp_capture.js'

// marvin#421: Playwright's chromium.launch rejects Electron's app-dir argument ("Arguments can not specify page to be
// opened"), so UI PRs had no screenshots and were refused. Capture now launches Electron itself and attaches over CDP.

function fakeProc() {
  const p = new EventEmitter()
  p.exitCode = null
  p.kills = []
  p.kill = (sig) => { p.kills.push(sig); if (sig === 'SIGKILL' || p.dieOnTerm) { p.exitCode = 0; p.emit('exit', 0) } return true }
  return p
}

function deps({
  connectFailures = 0, pages = [() => ({ url: () => 'file:///app/index.html' })], screenshotThrows = false, exitAt = null,
  bootSeqSteps = 0, blankFrame = false, hoverThrows = false
} = {}) {
  const proc = fakeProc()
  proc.dieOnTerm = true
  const buffers = []
  const hovers = []
  let bootCalls = 0
  let attempts = 0

  const locatorMocks = new Map()
  function getLocator(sel) {
    if (!locatorMocks.has(sel)) {
      locatorMocks.set(sel, {
        waitFor: vi.fn(async () => {}),
        count: vi.fn(async () => sel === '.boot-root' ? Math.max(0, bootSeqSteps - bootCalls++) : 0)
      })
    }
    return locatorMocks.get(sel)
  }

  const page = {
    url: () => 'file:///app/index.html',
    waitForLoadState: vi.fn(async () => {}),
    setViewportSize: vi.fn(async () => {}),
    locator: vi.fn((sel) => getLocator(sel)),
    keyboard: { press: vi.fn(async () => {}) },
    hover: vi.fn(async () => { if (hoverThrows) throw new Error('hover failed'); hovers.push(1) }),
    screenshot: vi.fn(async () => {
      if (screenshotThrows) throw new Error('screenshot failed')
      let buf
      if (blankFrame) {
        buf = Buffer.alloc(100, 0)
      } else {
        buf = Buffer.alloc(100)
        for (let i = 0; i < buf.length; i += 4) {
          buf[i] = (i * 7) % 256
          buf[i + 1] = (i * 11) % 256
          buf[i + 2] = (i * 13) % 256
          buf[i + 3] = 255
        }
      }
      buffers.push(buf)
      return buf
    }),
    evaluate: vi.fn(async (fn, data) => {
      // Simulate downsampling: browser returns 32x32 RGBA = 4096 values
      if (blankFrame) {
        return new Array(4096).fill(0)
      } else {
        const arr = new Array(4096)
        for (let i = 0; i < arr.length; i++) {
          arr[i] = (i * 7) % 256
        }
        return arr
      }
    })
  }

  const browser = {
    contexts: () => [{
      pages: () => pages.map((f) => (f ? { ...f(), ...page, url: f().url } : null)).filter(Boolean)
    }],
    close: vi.fn(async () => {})
  }

  const chromium = {
    connectOverCDP: vi.fn(async () => {
      attempts++
      if (exitAt !== null && attempts === exitAt) { proc.exitCode = 1; proc.emit('exit', 1) }
      if (attempts <= connectFailures) throw new Error('ECONNREFUSED')
      return browser
    })
  }

  const spawn = vi.fn(() => proc)
  return { proc, buffers, hovers, browser, chromium, spawn, page, locatorMocks }
}

const base = {
  electronBin: '/e', appDir: '/app', env: {}, outputPath: '/out/shot.png', pollMs: 1, findPort: async () => 9555,
  writeFile: vi.fn((p, d) => {})
}

describe('captureViaCdp', () => {
  it('launches Electron with a debugging port, attaches, screenshots the app window, and cleans up', async () => {
    const d = deps({ connectFailures: 2, bootSeqSteps: 0 })
    const r = await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, writeFile: base.writeFile, skipBoot: async () => {} })
    expect(r).toEqual({ ok: true, path: '/out/shot.png' })
    expect(d.spawn.mock.calls[0][1]).toEqual(['/app', '--no-sandbox', '--remote-debugging-port=9555'])
    expect(base.writeFile).toHaveBeenCalled()
    expect(d.browser.close).toHaveBeenCalled()
    expect(d.proc.kills[0]).toBe('SIGTERM')
  })

  it('never passes the app dir to chromium.launch (the broken path)', async () => {
    const d = deps({ bootSeqSteps: 0 })
    d.chromium.launch = vi.fn()
    await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, writeFile: base.writeFile, skipBoot: async () => {} })
    expect(d.chromium.launch).not.toHaveBeenCalled()
  })

  it('Electron exiting immediately is a clear error, not a hang', async () => {
    const d = deps({ connectFailures: 999, exitAt: 1 })
    const r = await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, attachTimeoutMs: 2000, skipBoot: async () => {} })
    expect(r.ok).toBe(false)
    expect(r.error).toMatch(/Electron exited \(code 1\) before the window opened/)
  })

  it('never attaching is a clear error within the timeout', async () => {
    const d = deps({ connectFailures: 999 })
    d.proc.dieOnTerm = false
    const r = await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, attachTimeoutMs: 30, skipBoot: async () => {} })
    expect(r).toMatchObject({ ok: false })
    expect(r.error).toMatch(/could not attach/)
    expect(d.proc.kills).toEqual(['SIGTERM', 'SIGKILL']) // still cleaned up, forcefully when TERM is ignored
  })

  it('no content window is a clear error, and still cleans up', async () => {
    const d = deps({ pages: [() => ({ url: () => 'devtools://x' })], bootSeqSteps: 0 })
    const r = await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, windowTimeoutMs: 20, skipBoot: async () => {} })
    expect(r.error).toMatch(/no app window/)
    expect(d.browser.close).toHaveBeenCalled()
    expect(d.proc.kills.length).toBeGreaterThan(0)
  })

  it('a failing screenshot is reported with its reason and cleans up', async () => {
    const d = deps({ screenshotThrows: true, bootSeqSteps: 0 })
    const r = await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, writeFile: base.writeFile, skipBoot: async () => {} })
    expect(r.ok).toBe(false)
    expect(r.error).toMatch(/screenshot failed/)
    expect(d.proc.kills.length).toBeGreaterThan(0)
  })

  it('spawn throwing (no Electron binary) is a clear error', async () => {
    const r = await captureViaCdp({ ...base, chromium: { connectOverCDP: vi.fn() }, spawn: () => { throw new Error('ENOENT') }, skipBoot: async () => {} })
    expect(r).toEqual({ ok: false, error: 'could not start Electron: ENOENT' })
  })

  it('detects and rejects blank frames', async () => {
    const d = deps({ blankFrame: true, bootSeqSteps: 0 })
    const r = await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, writeFile: base.writeFile, skipBoot: async () => {} })
    expect(r.ok).toBe(false)
    expect(r.error).toMatch(/blank frame/)
  })

  it('hovers on hoverSelector before screenshot when provided', async () => {
    const d = deps({ bootSeqSteps: 0 })
    await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, writeFile: base.writeFile, skipBoot: async () => {}, hoverSelector: '#target' })
    expect(d.page.hover).toHaveBeenCalledWith('#target')
  })

  it('skips boot sequence when skipBoot is called', async () => {
    const d = deps({ bootSeqSteps: 2 })
    const skipBootSpy = vi.fn(async () => {})
    await captureViaCdp({ ...base, chromium: d.chromium, spawn: d.spawn, writeFile: base.writeFile, skipBoot: skipBootSpy })
    expect(skipBootSpy).toHaveBeenCalled()
  })
})

describe('skipBootSequence', () => {
  it('waits for main to mount', async () => {
    const page = {
      locator: vi.fn(() => ({
        waitFor: vi.fn(async () => {}),
        count: vi.fn(async () => 0)
      })),
      keyboard: { press: vi.fn(async () => {}) }
    }
    await skipBootSequence(page)
    const mainLocator = page.locator.mock.calls.find(c => c[0] === 'main')
    expect(mainLocator).toBeDefined()
  })

  it('presses Escape while .boot-root exists', async () => {
    let bootCount = 2
    const page = {
      locator: vi.fn((sel) => ({
        waitFor: vi.fn(async () => {}),
        count: vi.fn(async () => sel === '.boot-root' ? Math.max(0, bootCount--) : 0)
      })),
      keyboard: { press: vi.fn(async () => {}) }
    }
    await skipBootSequence(page, { maxTries: 10, tryIntervalMs: 1 })
    expect(page.keyboard.press).toHaveBeenCalledWith('Escape')
  })

  it('breaks early once .boot-root is gone and i > 4', async () => {
    let calls = 0
    const page = {
      locator: vi.fn((sel) => ({
        waitFor: vi.fn(async () => {}),
        count: vi.fn(async () => { calls++; return 0 })
      })),
      keyboard: { press: vi.fn(async () => {}) }
    }
    await skipBootSequence(page, { maxTries: 100, tryIntervalMs: 1 })
    expect(calls).toBeLessThan(100)
  })
})

describe('freePort', () => {
  it('returns a port nothing is listening on, even when a common one is taken', async () => {
    const busy = net.createServer().listen(0)
    await new Promise((r) => busy.once('listening', r))
    const p = await freePort()
    expect(p).toBeGreaterThan(0)
    expect(p).not.toBe(busy.address().port)
    const probe = net.createServer().listen(p)
    await new Promise((res, rej) => { probe.once('listening', res); probe.once('error', rej) })
    probe.close()
    busy.close()
  })
})
