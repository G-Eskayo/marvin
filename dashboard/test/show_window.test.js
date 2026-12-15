// `marvin show` windows (G-Eskayo/marvin#715) with Electron faked: one window per project, reused; a window closed
// mid-show; two shows racing; the sandboxed page's protocol and network block. Real files in a throwaway folder.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { EventEmitter } from 'events'
import { mkdtempSync, rmSync, mkdirSync, writeFileSync, realpathSync, symlinkSync, unlinkSync, lstatSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { createShowWindows, installShowSession, showRequestOk, showFrameCsp, SHOW_PARTITION } from '../electron/main/show_window.js'
import { readFileForView, fileFromBuffer } from '../electron/main/outbox.js'
import { checkShowPath } from '../electron/main/show.js'
import { SHOW_WEB_PARTITION, GITHUB_PARTITION, partitionFor } from '../electron/main/show_web.js'
import { createBoundsStore } from '../electron/main/show_bounds.js'

let root
beforeEach(() => { root = realpathSync(mkdtempSync(path.join(tmpdir(), 'show-win-'))) })
afterEach(() => rmSync(root, { recursive: true, force: true }))
const put = (rel, data = 'x') => {
  const full = path.join(root, rel)
  mkdirSync(path.dirname(full), { recursive: true })
  writeFileSync(full, data)
  return full
}
// The test folder is under the OS temp dir, which the real check refuses; this one judges roots only.
const checkPath = (p, opts) => {
  const r = checkShowPath(p, opts)
  if (!r.ok && /temp folder/.test(r.reason)) {
    const real = realpathSync(p)
    const inside = (opts.roots || []).some((x) => real === x || real.startsWith(x + path.sep))
    if (!inside) return { ok: false, reason: 'Outside the folders MARVIN shows from' }
    const st = lstatSync(real)
    return st.isFile() ? { ok: true, real, size: st.size } : { ok: false, reason: 'Only a file can be shown, not a folder' }
  }
  return r
}

function fakeSession() {
  const ses = new EventEmitter()
  ses.webRequest = { onBeforeRequest: vi.fn((fn) => { ses.filter = fn }) }
  ses.protocol = { handle: vi.fn((scheme, fn) => { ses.scheme = scheme; ses.handler = fn }) }
  ses.setPermissionRequestHandler = vi.fn((fn) => { ses.permission = fn })
  ses.setPermissionCheckHandler = vi.fn((fn) => { ses.permissionCheck = fn })
  ses.clearStorageData = vi.fn(async () => {})
  ses.cookies = { on: vi.fn((event, fn) => { ses.onCookieChange = fn }), get: vi.fn(async () => []) }
  return ses
}

function fakeElectron() {
  const sessions = {}
  const windows = []
  class BrowserWindow extends EventEmitter {
    constructor(opts) {
      super()
      this.opts = opts
      this.destroyed = false
      this.webContents = new EventEmitter()
      this.webContents.send = vi.fn()
      this.webContents.setWindowOpenHandler = (fn) => { this.openHandler = fn }
      this.focus = vi.fn()
      this.show = vi.fn()
      this.restore = vi.fn()
      this.isMinimized = () => false
      this.isDestroyed = () => this.destroyed
      windows.push(this)
    }
    ready() { this.emit('ready-to-show') }
    close() { this.destroyed = true; this.emit('closed') }
  }
  const session = { fromPartition: vi.fn((p) => (sessions[p] ||= fakeSession())) }
  return { BrowserWindow, session, sessions, windows }
}

const PROJECTS = () => [
  { id: 'marvin', name: 'MARVIN', repo: 'G-Eskayo/marvin', localPaths: [path.join(root, 'agents')] },
  { id: 'seal', name: 'Seal Speak', repo: 'G-Eskayo/clarity-captions', localPaths: [path.join(root, 'cc')] }
]

function make(extra = {}) {
  const e = fakeElectron()
  const loadPage = vi.fn()
  const focusApp = vi.fn()
  let n = 0
  const sw = createShowWindows({
    BrowserWindow: e.BrowserWindow,
    session: e.session,
    preload: '/app/preload.cjs',
    loadPage,
    roots: () => [path.join(root, 'agents'), path.join(root, 'cc'), path.join(root, 'outbox')],
    context: () => ({ projects: PROJECTS(), outboxRoot: path.join(root, 'outbox') }),
    readFileForView,
    fileFromBuffer,
    focusApp,
    newId: () => `f${++n}`,
    checkPath,
    ...extra
  })
  return { ...e, sw, loadPage, focusApp }
}

describe('one window per project, reused', () => {
  it('opens a window for a project, then reuses it for the next item, and brings it forward each time', async () => {
    const a = put('agents/docs/a.md', '# A')
    const b = put('agents/docs/b.png', 'not really a png')
    const { sw, windows, loadPage, focusApp } = make()
    const r1 = await sw.show({ kind: 'file', path: a })
    expect(r1).toMatchObject({ ok: true, project: 'marvin', window: 'opened' })
    expect(windows).toHaveLength(1)
    expect(loadPage).toHaveBeenCalledWith(windows[0], 'show=marvin')
    windows[0].ready()
    const r2 = await sw.show({ kind: 'file', path: b })
    expect(r2).toMatchObject({ ok: true, project: 'marvin', window: 'reused' })
    expect(windows).toHaveLength(1)
    expect(windows[0].webContents.send).toHaveBeenLastCalledWith('show:item', expect.objectContaining({ label: 'b.png', kind: 'image' }))
    expect(windows[0].focus).toHaveBeenCalled()
    expect(focusApp).toHaveBeenCalledTimes(2)
  })

  it('two projects at once: each gets its own window, and each keeps its own item', async () => {
    const a = put('agents/a.md', '# A')
    const s = put('cc/s.md', '# S')
    const { sw, windows } = make()
    const [r1, r2] = await Promise.all([sw.show({ kind: 'file', path: a }), sw.show({ kind: 'file', path: s })])
    expect([r1.project, r2.project]).toEqual(['marvin', 'seal'])
    expect(windows).toHaveLength(2)
    expect(sw.current(windows[0].webContents).label).toBe('a.md')
    expect(sw.current(windows[1].webContents).label).toBe('s.md')
    expect((await sw.read(windows[1].webContents)).content).toBe('# S')
  })

  it('two shows racing for one project make one window, and the later item wins', async () => {
    const a = put('agents/a.md', 'A')
    const b = put('agents/b.md', 'B')
    const { sw, windows } = make()
    await Promise.all([sw.show({ kind: 'file', path: a }), sw.show({ kind: 'file', path: b })])
    expect(windows).toHaveLength(1)
    expect(sw.current(windows[0].webContents).label).toBe('b.md')
  })

  it('a window Gil closed is opened again by the next show (closed mid-show too)', async () => {
    const a = put('agents/a.md', 'A')
    const { sw, windows } = make()
    await sw.show({ kind: 'file', path: a })
    windows[0].close()
    const r = await sw.show({ kind: 'file', path: a })
    expect(r.window).toBe('opened')
    expect(windows).toHaveLength(2)
    // Closed after the show found it but before it was told the item: the item is not lost.
    let closeNext = true
    const slow = make({ prHead: async () => ({ sha: 'a'.repeat(40) }) })
    await slow.sw.show({ kind: 'file', path: a })
    slow.windows[0].ready()
    const orig = slow.windows[0].webContents.send
    slow.windows[0].isDestroyed = () => { if (closeNext) { closeNext = false; return false } return true }
    const r2 = await slow.sw.show({ kind: 'file', path: a })
    expect(r2.ok).toBe(true)
    expect(slow.windows.length).toBe(2)
    expect(orig).not.toHaveBeenCalledWith('show:item', expect.anything(), expect.anything())
  })

  it('a refused path opens nothing', async () => {
    put('secret/x.png')
    const { sw, windows } = make()
    for (const body of [{ kind: 'file', path: path.join(root, 'secret/x.png') }, { kind: 'file', path: path.join(root, 'agents/../secret/x.png') }, { kind: 'file', path: path.join(root, 'agents/missing.png') }, { kind: 'nope' }]) {
      const r = await sw.show(body)
      expect(r.ok, JSON.stringify(body)).toBe(false)
    }
    expect(windows).toHaveLength(0)
  })

  it('the window is the app page on its own sandboxed session, never navigating away', async () => {
    const a = put('agents/a.md', 'A')
    const { sw, windows, sessions } = make()
    await sw.show({ kind: 'file', path: a })
    const w = windows[0]
    expect(w.opts.webPreferences).toMatchObject({ partition: SHOW_PARTITION, contextIsolation: true, nodeIntegration: false, nodeIntegrationInSubFrames: false, webviewTag: false, preload: '/app/preload.cjs' })
    expect(w.openHandler()).toEqual({ action: 'deny' })
    const nav = { preventDefault: vi.fn() }
    w.webContents.emit('will-navigate', nav, 'https://evil.example/')
    expect(nav.preventDefault).toHaveBeenCalled()
    const frameNav = { isMainFrame: false, url: 'https://evil.example/', preventDefault: vi.fn() }
    w.webContents.emit('will-frame-navigate', frameNav)
    expect(frameNav.preventDefault).toHaveBeenCalled()
    expect(sessions[SHOW_PARTITION].scheme).toBe('marvin-mockup')
  })

  it('a label is only the title: the file\'s own name decides how it is drawn (found live: a label hid an image)', async () => {
    const png = put('agents/shot.png', Buffer.from('89504e470d0a1a0a0000000d49484452', 'hex'))
    const { sw, windows } = make()
    await sw.show({ kind: 'file', path: png, label: 'A screenshot from earlier' })
    expect(sw.current(windows[0].webContents).label).toBe('A screenshot from earlier')
    expect((await sw.read(windows[0].webContents)).kind).toBe('image')
  })

  it('a huge file shows as a card, not a frozen window', async () => {
    const big = put('agents/huge.png', Buffer.alloc(16 * 1024 * 1024, 1))
    const { sw, windows } = make()
    await sw.show({ kind: 'file', path: big })
    const f = await sw.read(windows[0].webContents)
    expect(f.kind).toBe('other')
    expect(f.reason).toMatch(/Too large/)
  })

  it('a file deleted after it was shown reads as gone, not an error thrown', async () => {
    const a = put('agents/a.md', 'A')
    const { sw, windows } = make()
    await sw.show({ kind: 'file', path: a })
    unlinkSync(a)
    const f = await sw.read(windows[0].webContents)
    expect(f.kind).toBe('other')
    expect(f.reason).toMatch(/gone/)
  })
})

describe('HTML in the sandboxed frame', () => {
  const page = '<script>try{parent.document.title="x"}catch(e){};fetch("https://evil.example/")</script><script src="app.js"></script>'

  it('serves the page and its own folder only, with the mock-up CSP, and nothing once replaced', async () => {
    const html = put('agents/docs/design/m/index.html', page)
    put('agents/docs/design/m/app.js', 'window.x=1')
    put('agents/docs/secret.md', 'no')
    const { sw, windows, sessions } = make()
    const r = await sw.show({ kind: 'file', path: html })
    expect(r.kind).toBe('html')
    const item = sw.current(windows[0].webContents)
    expect(item.frameUrl).toBe('marvin-mockup://f1/index.html')
    expect(item.read).toBeUndefined() // the page never sees how files are read
    const h = sessions[SHOW_PARTITION].handler
    const ok = await h({ url: 'marvin-mockup://f1/index.html' })
    expect(ok.status).toBe(200)
    expect(ok.headers.get('content-security-policy')).toMatch(/connect-src marvin-mockup:/)
    // Only the app page may frame it (a real run found the mock-up CSP's frame-ancestors 'none' blanked the frame).
    expect(ok.headers.get('content-security-policy')).toMatch(/frame-ancestors file:(;|$)/)
    expect(showFrameCsp('http://localhost:5173/x')).toMatch(/frame-ancestors file: http:\/\/localhost:5173(;|$)/)
    expect(showFrameCsp('not a url')).toMatch(/frame-ancestors file:(;|$)/)
    expect((await h({ url: 'marvin-mockup://f1/app.js' })).status).toBe(200)
    for (const u of ['marvin-mockup://f1/../secret.md', 'marvin-mockup://f1/%2e%2e/secret.md', 'marvin-mockup://f1/%252e%252e/secret.md', 'marvin-mockup://f1/..%2fsecret.md', 'marvin-mockup://zzz/index.html']) {
      expect((await h({ url: u })).status, u).not.toBe(200)
    }
    // A symlink in the page's folder pointing out is refused like any other path.
    symlinkSync(path.join(root, 'agents/docs/secret.md'), path.join(root, 'agents/docs/design/m/leak.md'))
    expect((await h({ url: 'marvin-mockup://f1/leak.md' })).status).not.toBe(200)
    // The next show replaces the page: the old frame id serves nothing.
    windows[0].ready()
    await sw.show({ kind: 'file', path: put('agents/n.md', 'n') })
    expect((await h({ url: 'marvin-mockup://f1/index.html' })).status).toBe(404)
  })

  it('the session cancels every request but the app page and the sandboxed page', () => {
    for (const u of ['file:///app/out/renderer/index.html', 'marvin-mockup://f1/index.html', 'data:image/png;base64,AA', 'blob:file:///x']) expect(showRequestOk(u), u).toBe(true)
    for (const u of ['https://evil.example/', 'http://127.0.0.1:7879/show', 'ws://evil/', 'prmedia://media/x', 'javascript:alert(1)']) expect(showRequestOk(u), u).toBe(false)
    expect(showRequestOk('http://localhost:5173/src/main.jsx', 'http://localhost:5173')).toBe(true)
    expect(showRequestOk('ws://localhost:5173/', 'http://localhost:5173')).toBe(true)
    expect(showRequestOk('http://localhost:5174/', 'http://localhost:5173')).toBe(false)
    const ses = fakeSession()
    installShowSession(ses, () => {})
    const cb = vi.fn()
    ses.permission(null, 'media', cb)
    expect(cb).toHaveBeenCalledWith(false)
    const item = { cancel: vi.fn() }
    ses.emit('will-download', { preventDefault: vi.fn() }, item)
    expect(item.cancel).toHaveBeenCalled()
  })
})

describe('PR files', () => {
  const sha = 'a990349dbd151f99eb4e17b84b150935aa673bb3'
  const files = { 'docs/design/m/index.html': '<p>mock</p>', 'docs/design/m/shot.png': Buffer.from('89504e470d0a1a0a0000000d49484452', 'hex'), 'docs/plan.md': '# Plan\n![s](design/m/shot.png)' }
  const source = { read: vi.fn(async (_t, f) => (f in files ? { ok: true, body: Buffer.from(files[f]), mime: 'text/html' } : { ok: false, reason: 'gone' })) }

  it('reads a PR file at the head commit and opens it in its repo\'s project window', async () => {
    const { sw, windows } = make({ source, prHead: async () => ({ sha, ref: 'design/924' }) })
    const r = await sw.show({ kind: 'pr', repo: 'G-Eskayo/marvin', number: 934, path: 'docs/plan.md' })
    expect(r).toMatchObject({ ok: true, project: 'marvin' })
    expect(source.read).toHaveBeenCalledWith(expect.objectContaining({ sha, number: 934 }), 'docs/plan.md')
    expect((await sw.read(windows[0].webContents)).content).toMatch(/# Plan/)
    const img = await sw.image(windows[0].webContents, 'design/m/shot.png')
    expect(img.ok).toBe(true)
    expect((await sw.image(windows[0].webContents, '../../etc/passwd')).ok).toBe(false)
    expect((await sw.image(windows[0].webContents, '/etc/passwd')).ok).toBe(false)
  })

  it('a deleted branch or a missing PR is a plain refusal, no window', async () => {
    const { sw, windows } = make({ source, prHead: async () => null })
    expect((await sw.show({ kind: 'pr', repo: 'G-Eskayo/marvin', number: 9999, path: 'docs/plan.md' })).reason).toMatch(/wasn't found/)
    const gone = make({ source, prHead: async () => ({ sha }) })
    expect((await gone.sw.show({ kind: 'pr', repo: 'G-Eskayo/marvin', number: 934, path: 'docs/nope.md' })).ok).toBe(false)
    expect(windows.length + gone.windows.length).toBe(0)
  })

  it('a web address is a link card in the named project\'s window when this Mac can\'t draw pages', async () => {
    const { sw, windows } = make()
    const r = await sw.show({ kind: 'url', url: 'https://example.com/', project: 'seal' })
    expect(r).toMatchObject({ ok: true, project: 'seal', kind: 'link' })
    expect(await sw.read(windows[0].webContents)).toBeNull()
  })
})

describe('the history strip', () => {
  const memStore = (initial = {}) => {
    let saved = JSON.parse(JSON.stringify(initial))
    return { load: vi.fn(() => JSON.parse(JSON.stringify(saved))), save: vi.fn((o) => { saved = JSON.parse(JSON.stringify(o)) }), get: () => saved }
  }

  it('each project keeps its own earlier items, newest first; showing one again moves it to the front', async () => {
    const a = put('agents/a.md', 'A')
    const b = put('agents/b.md', 'B')
    const s = put('cc/s.md', 'S')
    const store = memStore()
    const { sw, windows } = make({ history: store })
    await sw.show({ kind: 'file', path: a })
    await sw.show({ kind: 'file', path: s })
    await sw.show({ kind: 'file', path: b })
    await sw.show({ kind: 'file', path: a, label: 'A again' })
    const marvin = sw.current(windows[0].webContents)
    expect(marvin.history.map((h) => h.label)).toEqual(['A again', 'b.md'])
    expect(marvin.historyId).toBe(marvin.history[0].id)
    expect(sw.current(windows[1].webContents).history.map((h) => h.label)).toEqual(['s.md'])
    expect(marvin.history[0].request).toBeUndefined() // the page never sees the stored request
    expect(store.get().marvin).toHaveLength(2)
  })

  it('a click shows the earlier item again; a file deleted since is refused, not shown stale', async () => {
    const a = put('agents/a.md', 'A')
    const b = put('agents/b.md', 'B')
    const { sw, windows } = make({ history: memStore() })
    await sw.show({ kind: 'file', path: a })
    await sw.show({ kind: 'file', path: b })
    windows[0].ready()
    const older = sw.current(windows[0].webContents).history.find((h) => h.label === 'a.md')
    expect((await sw.select(windows[0].webContents, older.id)).ok).toBe(true)
    expect(sw.current(windows[0].webContents).label).toBe('a.md')
    unlinkSync(b)
    const gone = sw.current(windows[0].webContents).history.find((h) => h.label === 'b.md')
    const r = await sw.select(windows[0].webContents, gone.id)
    expect(r.ok).toBe(false)
    expect(sw.current(windows[0].webContents).label).toBe('a.md')
    expect((await sw.select(windows[0].webContents, 'not-an-id')).ok).toBe(false)
  })

  it('history survives a restart, is capped, and a corrupt or unwritable store never breaks a show', async () => {
    const a = put('agents/a.md', 'A')
    const store = memStore()
    const first = make({ history: store })
    for (let i = 0; i < 25; i++) await first.sw.show({ kind: 'file', path: put(`agents/f${i}.md`, `${i}`) })
    expect(store.get().marvin).toHaveLength(20)
    const second = make({ history: store })
    await second.sw.show({ kind: 'file', path: a })
    expect(second.sw.current(second.windows[0].webContents).history).toHaveLength(20)
    expect(second.sw.current(second.windows[0].webContents).history[1].label).toBe('f24.md')
    const broken = make({ history: { load: () => { throw new Error('corrupt') }, save: () => { throw new Error('read-only') } } })
    expect((await broken.sw.show({ kind: 'file', path: a })).ok).toBe(true)
    const junk = make({ history: { load: () => 'nonsense', save: () => {} } })
    expect((await junk.sw.show({ kind: 'file', path: a })).ok).toBe(true)
  })
})

// Owner's answers on PR #1029: a web address renders in the window (with the link card as the fallback), and a new
// window opens with the size and place of the last one Gil moved.
function fakeWebView() {
  const views = []
  class WebContentsView {
    constructor(opts) {
      this.opts = opts
      this.webContents = new EventEmitter()
      this.webContents.loadURL = vi.fn(() => Promise.resolve())
      this.webContents.close = vi.fn()
      this.webContents.setWindowOpenHandler = () => {}
      this.setBounds = vi.fn()
      views.push(this)
    }
  }
  return { WebContentsView, views }
}
const withWeb = (extra = {}) => {
  const v = fakeWebView()
  const m = make({ WebContentsView: v.WebContentsView, ...extra })
  for (const w of m.windows) w.contentView = { addChildView: vi.fn(), removeChildView: vi.fn() }
  return { ...m, views: v.views }
}
// fakeElectron's windows get a contentView and bounds here (only these tests need them).
function decorate(win, b = { x: 0, y: 25, width: 920, height: 760 }) {
  win.contentView = win.contentView || { children: new Set(), addChildView: vi.fn(function (v) { this.children.add(v) }), removeChildView: vi.fn(function (v) { this.children.delete(v) }) }
  win.bounds = win.bounds || b
  win.getBounds = () => win.bounds
  win.getContentBounds = () => ({ x: 0, y: 0, width: win.bounds.width, height: win.bounds.height })
  return win
}

describe('a web address renders in the window', () => {
  it('loads the page in its own view under the header, sends its state, and the window page lays it out', async () => {
    const { sw, windows, views, sessions } = withWeb()
    const r = await sw.show({ kind: 'url', url: 'https://example.com/a', project: 'seal' })
    expect(r).toMatchObject({ ok: true, kind: 'link', project: 'seal' })
    const w = decorate(windows[0])
    expect(views).toHaveLength(1)
    expect(views[0].opts.webPreferences.partition).toBe(SHOW_WEB_PARTITION)
    expect(sessions[SHOW_WEB_PARTITION].filter).toBeTypeOf('function') // its own rules, not the app window's
    expect(sw.current(w.webContents).web).toEqual({ state: 'loading', url: 'https://example.com/a' })
    w.ready()
    sw.setWebBounds(w.webContents, { x: 0, y: 52, width: 920, height: 708 })
    views[0].webContents.emit('dom-ready')
    expect(w.contentView.children.has(views[0])).toBe(true)
    expect(views[0].setBounds).toHaveBeenLastCalledWith({ x: 0, y: 52, width: 920, height: 708 })
    expect(w.webContents.send).toHaveBeenLastCalledWith('show:web', { state: 'loaded', url: 'https://example.com/a' })
  })

  it('a page that fails falls back to the card, said to the window page', async () => {
    const { sw, windows, views } = withWeb()
    await sw.show({ kind: 'url', url: 'https://down.example/' })
    const w = decorate(windows[0])
    w.ready()
    views[0].webContents.emit('did-fail-load', {}, -105, 'ERR_NAME_NOT_RESOLVED', 'https://down.example/', true)
    expect(sw.current(w.webContents).web).toMatchObject({ state: 'failed', reason: expect.stringMatching(/ERR_NAME_NOT_RESOLVED/) })
    expect(w.webContents.send).toHaveBeenLastCalledWith('show:web', expect.objectContaining({ state: 'failed' }))
  })

  it('the next item replaces the page: the old view is closed and its late events are ignored', async () => {
    const a = put('agents/a.md', '# A')
    const { sw, windows, views } = withWeb()
    await sw.show({ kind: 'url', url: 'https://example.com/a', project: 'marvin' })
    const w = decorate(windows[0])
    w.ready()
    views[0].webContents.emit('dom-ready')
    expect(w.contentView.children.has(views[0])).toBe(true)
    await sw.show({ kind: 'file', path: a })
    expect(windows).toHaveLength(1)
    expect(views[0].webContents.close).toHaveBeenCalled()
    expect(w.contentView.children.size).toBe(0)
    const sends = w.webContents.send.mock.calls.length
    views[0].webContents.emit('did-fail-load', {}, -106, 'x', 'https://example.com/a', true)
    expect(w.webContents.send.mock.calls.length).toBe(sends)
    expect(sw.current(w.webContents).kind).toBe('markdown')
    // a second address gets a fresh view
    await sw.show({ kind: 'url', url: 'https://example.com/b', project: 'marvin' })
    expect(views).toHaveLength(2)
  })

  it('closing the window closes its page', async () => {
    const { sw, windows, views } = withWeb()
    await sw.show({ kind: 'url', url: 'https://example.com/a' })
    decorate(windows[0]).close()
    expect(views[0].webContents.close).toHaveBeenCalled()
  })

  it('a local dev server Gil asked to see may be reached by its page; nothing else local', async () => {
    const { sw, sessions } = withWeb()
    await sw.show({ kind: 'url', url: 'http://localhost:5173/' })
    const cb = vi.fn()
    sessions[SHOW_WEB_PARTITION].filter({ url: 'http://localhost:5173/src/main.jsx' }, cb)
    sessions[SHOW_WEB_PARTITION].filter({ url: 'http://127.0.0.1:7879/show' }, cb)
    expect(cb.mock.calls).toEqual([[{ cancel: false }], [{ cancel: true }]])
  })

  it('bounds from a window that isn\'t a show window are ignored', async () => {
    const { sw } = withWeb()
    expect(sw.setWebBounds(new EventEmitter(), { x: 0, y: 0, width: 10, height: 10 })).toBeNull()
  })
})

describe('a new window opens where the last one was moved', () => {
  let file
  beforeEach(() => { file = path.join(root, 'state', 'show-window-bounds.json') })
  const areas = () => [{ x: 0, y: 25, width: 1512, height: 920 }]

  it('first window: the default size, centred; then moved: the next project\'s window opens there', async () => {
    const a = put('agents/a.md', 'A')
    const s = put('cc/s.md', 'S')
    const bounds = createBoundsStore(file)
    const { sw, windows } = make({ bounds, screenAreas: areas })
    await sw.show({ kind: 'file', path: a })
    expect(windows[0].opts).toMatchObject({ width: 920, height: 760, center: true })
    expect(windows[0].opts.x).toBeUndefined()
    const w = decorate(windows[0], { x: 700, y: 60, width: 800, height: 850 })
    w.emit('moved')
    await sw.show({ kind: 'file', path: s })
    expect(windows[1].opts).toMatchObject({ x: 700, y: 60, width: 800, height: 850 })
    expect(windows[1].opts.center).toBeUndefined()
  })

  it('a resize counts too, and the latest of several windows wins; it survives a restart (the file)', async () => {
    const a = put('agents/a.md', 'A')
    const s = put('cc/s.md', 'S')
    const { sw, windows } = make({ bounds: createBoundsStore(file), screenAreas: areas })
    await sw.show({ kind: 'file', path: a })
    await sw.show({ kind: 'file', path: s })
    decorate(windows[0], { x: 10, y: 30, width: 600, height: 500 }).emit('moved')
    decorate(windows[1], { x: 400, y: 100, width: 1000, height: 700 }).emit('resized')
    const again = make({ bounds: createBoundsStore(file), screenAreas: areas })
    await again.sw.show({ kind: 'file', path: a })
    expect(again.windows[0].opts).toMatchObject({ x: 400, y: 100, width: 1000, height: 700 })
  })

  it('a saved place on a screen that is gone opens at the default instead; a broken screen list too', async () => {
    const a = put('agents/a.md', 'A')
    const bounds = createBoundsStore(file)
    bounds.save({ x: 3000, y: 100, width: 1000, height: 900 })
    const { sw, windows } = make({ bounds, screenAreas: areas })
    await sw.show({ kind: 'file', path: a })
    expect(windows[0].opts).toMatchObject({ width: 920, height: 760, center: true })
    const broken = make({ bounds, screenAreas: () => { throw new Error('no screen yet') } })
    await broken.sw.show({ kind: 'file', path: a })
    expect(broken.windows[0].opts).toMatchObject({ width: 920, height: 760, center: true })
  })

  it('a reused window stays where it is (only a new window takes the saved place)', async () => {
    const a = put('agents/a.md', 'A')
    const b = put('agents/b.md', 'B')
    const bounds = { load: vi.fn(() => null), save: vi.fn() }
    const { sw, windows } = make({ bounds, screenAreas: areas })
    await sw.show({ kind: 'file', path: a })
    windows[0].ready()
    await sw.show({ kind: 'file', path: b })
    expect(windows).toHaveLength(1)
    expect(bounds.load).toHaveBeenCalledTimes(1)
  })

  it('a move after the window was destroyed saves nothing', async () => {
    const a = put('agents/a.md', 'A')
    const bounds = { load: () => null, save: vi.fn() }
    const { sw, windows } = make({ bounds, screenAreas: areas })
    await sw.show({ kind: 'file', path: a })
    const w = decorate(windows[0])
    w.destroyed = true
    w.emit('moved')
    expect(bounds.save).not.toHaveBeenCalled()
  })
})

describe('GitHub session management', () => {
  it('a GitHub URL opens in the persistent partition, a non-GitHub URL in the ephemeral one', async () => {
    const { sw, sessions } = make({ WebContentsView: class FakeView { constructor() { this.webContents = new EventEmitter(); this.webContents.loadURL = vi.fn(() => Promise.resolve()); this.setBounds = vi.fn() } } })
    await sw.show({ kind: 'url', url: 'https://github.com/G-Eskayo/marvin' })
    expect(sessions[GITHUB_PARTITION]).toBeDefined()
    await sw.show({ kind: 'url', url: 'https://example.com/' })
    expect(sessions[SHOW_WEB_PARTITION]).toBeDefined()
  })

  it('githubStatus() reports signed-in state based on logged_in cookie', async () => {
    const { sw, sessions } = make()
    // Ensure the GitHub session is created first
    await sw.githubStatus()
    const gitSes = sessions[GITHUB_PARTITION]
    gitSes.cookies.get = vi.fn(async () => [{ value: 'yes' }])
    const status = await sw.githubStatus()
    expect(status.signedIn).toBe(true)
    gitSes.cookies.get = vi.fn(async () => [])
    const status2 = await sw.githubStatus()
    expect(status2.signedIn).toBe(false)
  })

  it('githubStatus() fails closed on dependency errors', async () => {
    const { sw, sessions } = make({ WebContentsView: class FakeView { constructor() { this.webContents = new EventEmitter(); this.webContents.loadURL = vi.fn(() => Promise.resolve()); this.setBounds = vi.fn() } } })
    // First create the GitHub session by showing a GitHub URL
    await sw.show({ kind: 'url', url: 'https://github.com/G-Eskayo/marvin', project: 'marvin' })
    const gitSes = sessions[GITHUB_PARTITION]
    gitSes.cookies.get = vi.fn(async () => { throw new Error('cookies unavailable') })
    const status = await sw.githubStatus()
    expect(status.signedIn).toBe(false)
  })

  it('githubSignOut() clears the partition storage and broadcasts to all windows', async () => {
    const { sw, windows, sessions } = make({ WebContentsView: class FakeView { constructor() { this.webContents = new EventEmitter(); this.webContents.loadURL = vi.fn(() => Promise.resolve()); this.setBounds = vi.fn() } } })
    await sw.show({ kind: 'url', url: 'https://github.com/G-Eskayo/marvin', project: 'marvin' })
    windows[0].ready()
    const gitSes = sessions[GITHUB_PARTITION]
    expect(gitSes).toBeDefined()
    gitSes.clearStorageData = vi.fn(async () => {})
    await sw.githubSignOut()
    expect(gitSes.clearStorageData).toHaveBeenCalled()
    expect(windows[0].webContents.send).toHaveBeenCalledWith('show:github', { signedIn: false })
  })

  it('githubSignOut() twice back-to-back is safe', async () => {
    const { sw } = make()
    await expect(Promise.resolve().then(() => sw.githubSignOut()).then(() => sw.githubSignOut())).resolves.toBeUndefined()
  })

  it('cookie-change listener broadcasts to all show windows', async () => {
    const { sw, windows, sessions } = make({ WebContentsView: class FakeView { constructor() { this.webContents = new EventEmitter(); this.webContents.loadURL = vi.fn(() => Promise.resolve()); this.setBounds = vi.fn() } } })
    await sw.show({ kind: 'url', url: 'https://github.com/G-Eskayo/marvin', project: 'marvin' })
    windows[0].ready()
    const gitSes = sessions[GITHUB_PARTITION]
    expect(gitSes).toBeDefined()
    expect(gitSes.onCookieChange).toBeDefined()
    gitSes.cookies.get = vi.fn(async () => [{ value: 'yes' }])
    const initialCallCount = windows[0].webContents.send.mock.calls.length
    await gitSes.onCookieChange()
    // Check if send was called with show:github after the cookie change
    const hasGithubUpdate = windows[0].webContents.send.mock.calls.slice(initialCallCount).some((call) => call[0] === 'show:github')
    expect(hasGithubUpdate).toBe(true)
  })
})

describe('marvin show links back (marvin#1066)', () => {
  it('a show without a pane works as before (no origin)', async () => {
    const a = put('agents/a.md', 'A')
    const mockOriginOf = vi.fn()  // should not be called
    const { sw, windows } = make({ originOf: mockOriginOf })
    // Show without fromChat
    const r = await sw.show({ kind: 'file', path: a })
    expect(r.ok).toBe(true)
    const item = sw.current(windows[0].webContents)
    expect(item.origin).toBeNull()
    expect(mockOriginOf).not.toHaveBeenCalled()
  })

  it('a malformed fromChat id is dropped at parseShowRequest', async () => {
    // Invalid formats should be silently dropped
    const a = put('agents/a.md', 'A')
    const mockOriginOf = vi.fn()
    const { sw, windows } = make({ originOf: mockOriginOf })

    for (const bad of ['not-hex', '0123456789abcde', '0123456789abcdef0', '0123456789ABCDEF', '', null]) {
      const r = await sw.show({ kind: 'file', path: a, fromChat: bad })
      expect(r.ok).toBe(true)
      const item = sw.current(windows[0].webContents)
      expect(item.origin).toBeNull()
    }
    expect(mockOriginOf).not.toHaveBeenCalled()
  })

  it('jumpBack exported and works without originOf configuration', async () => {
    const a = put('agents/a.md', 'A')
    const { sw, windows } = make({ originOf: null, focusChat: null })

    await sw.show({ kind: 'file', path: a })
    const result = await sw.jumpBack(windows[0].webContents)

    // With no originOf, jumpBack should fail gracefully
    expect(result.ok).toBe(false)
  })
})

describe('webPartition: the pane and its filtered session are always the same partition (review finding)', () => {
  it('a caller-chosen webPartition is the one the pane opens in, and that session has the filter', async () => {
    const { sw, views, sessions } = withWeb({ webPartition: 'marvin-show-web-test' })
    await sw.show({ kind: 'url', url: 'https://example.com/a', project: 'seal' })
    expect(views[0].opts.webPreferences.partition).toBe('marvin-show-web-test')
    expect(sessions['marvin-show-web-test'].filter).toBeTypeOf('function')
    expect(sessions[SHOW_WEB_PARTITION]).toBeUndefined() // never an unfiltered session under the default name
  })

  it('a local page also opens in the chosen partition, so its local-network rules apply', async () => {
    const { sw, views, sessions } = withWeb({ webPartition: 'marvin-show-web-test' })
    await sw.show({ kind: 'url', url: 'http://localhost:5173/', project: 'seal' })
    expect(views[0].opts.webPreferences.partition).toBe('marvin-show-web-test')
    expect(sessions['marvin-show-web-test'].filter).toBeTypeOf('function')
  })

  it('GitHub still opens in its persistent partition whatever webPartition is', async () => {
    const { sw, views, sessions } = withWeb({ webPartition: 'marvin-show-web-test' })
    await sw.show({ kind: 'url', url: 'https://github.com/G-Eskayo/marvin/pull/1', project: 'marvin' })
    expect(views[0].opts.webPreferences.partition).toBe(GITHUB_PARTITION)
    expect(sessions['marvin-show-web-test']).toBeUndefined()
  })
})
