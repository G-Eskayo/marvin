import { describe, it, expect } from 'vitest'
import { openLink, windowOpenHandler, navigationGuard } from '../electron/main/external_links.js'

// A fake execFile: answers each call from a queue of errors and records what was asked.
function fakeRun(errors = []) {
  const calls = []
  const run = (cmd, args, opts, cb) => {
    calls.push({ cmd, args })
    cb(errors.shift() || null, '', '')
  }
  return { run, calls }
}
function fakeExternal() {
  const opened = []
  return { openExternal: async (u) => { opened.push(u) }, opened }
}
const PR = 'https://github.com/G-Eskayo/marvin/pull/657'

describe('Links clicked in the dashboard open in the browser you are signed in to', () => {
  it('opens a web link in Google Chrome when it is installed', async () => {
    const { run, calls } = fakeRun()
    const { openExternal, opened } = fakeExternal()
    expect(await openLink(PR, { run, appExists: () => true, openExternal })).toEqual({ ok: true, via: 'chrome' })
    expect(calls).toEqual([{ cmd: 'open', args: ['-a', 'Google Chrome', PR] }])
    expect(opened).toEqual([])
  })

  it('falls back to the default browser when Chrome is not installed', async () => {
    const { run, calls } = fakeRun()
    const { openExternal, opened } = fakeExternal()
    expect(await openLink(PR, { run, appExists: () => false, openExternal })).toEqual({ ok: true, via: 'default' })
    expect(calls).toEqual([])
    expect(opened).toEqual([PR])
  })

  it('falls back to the default browser when Chrome fails to open it', async () => {
    const { run } = fakeRun([new Error('LSOpenURLsWithRole() failed')])
    const { openExternal, opened } = fakeExternal()
    expect(await openLink(PR, { run, appExists: () => true, openExternal })).toEqual({ ok: true, via: 'default' })
    expect(opened).toEqual([PR])
  })

  it('sends mail links to the mail app, not Chrome', async () => {
    const { run, calls } = fakeRun()
    const { openExternal, opened } = fakeExternal()
    await openLink('mailto:a@example.com', { run, appExists: () => true, openExternal })
    expect(calls).toEqual([])
    expect(opened).toEqual(['mailto:a@example.com'])
  })

  it.each(['file:///etc/passwd', 'javascript:alert(1)', 'x-apple-script://run', '', null, '-a Calculator'])(
    'never opens %j anywhere', async (bad) => {
      const { run, calls } = fakeRun()
      const { openExternal, opened } = fakeExternal()
      expect((await openLink(bad, { run, appExists: () => true, openExternal })).ok).toBe(false)
      expect(calls).toEqual([])
      expect(opened).toEqual([])
    })
})

describe('A link that would open a new window', () => {
  it('never opens an Electron window (it would have no sign-in and the dashboard\'s own powers)', () => {
    const asked = []
    const handler = windowOpenHandler((u) => { asked.push(u) })
    expect(handler({ url: PR })).toEqual({ action: 'deny' })
    expect(asked).toEqual([PR])
  })

  it('still denies the window when opening the link throws', () => {
    const handler = windowOpenHandler(() => { throw new Error('boom') })
    expect(handler({ url: PR })).toEqual({ action: 'deny' })
  })
})

describe('Frame navigation to external URLs', () => {
  it('opens safe external URLs in the browser and prevents default navigation', () => {
    const asked = []
    const event = { preventDefault: () => {} }
    const guard = navigationGuard((u) => { asked.push(u) })
    guard(event, PR)
    expect(asked).toEqual([PR])
  })

  it('prevents navigation but does not open the browser for unsafe URLs', () => {
    const asked = []
    let prevented = false
    const event = { preventDefault: () => { prevented = true } }
    const guard = navigationGuard((u) => { asked.push(u) })
    guard(event, 'javascript:alert(1)')
    expect(asked).toEqual([])
    expect(prevented).toBe(true)
  })

  it('prevents navigation for file://, data:, and custom schemes', () => {
    const event = { preventDefault: () => {} }
    const guard = navigationGuard(() => {})
    const unsafe = [
      'file:///etc/passwd',
      'data:image/png;base64,iVBORw0KGgo=',
      'x-apple-script://run',
      'vbscript:alert(1)',
    ]
    for (const url of unsafe) {
      let prevented = false
      const e = { preventDefault: () => { prevented = true } }
      const asked = []
      const g = navigationGuard((u) => { asked.push(u) })
      g(e, url)
      expect(prevented).toBe(true)
      expect(asked).toEqual([])
    }
  })

  it('still opens the URL when the open callback throws', () => {
    let prevented = false
    const event = { preventDefault: () => { prevented = true } }
    const asked = []
    const guard = navigationGuard((u) => {
      asked.push(u)
      throw new Error('boom')
    })
    expect(() => guard(event, PR)).not.toThrow()
    expect(prevented).toBe(true)
    expect(asked).toEqual([PR])
  })
})
