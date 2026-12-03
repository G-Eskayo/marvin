import { describe, it, expect } from 'vitest'
import http from 'http'
import { createChatsReader, fetchChatsFrom, parseLocal } from '../electron/main/chat_tabs.js'

// marvin#1064: the live chat tabs on this Mac and the other one, for the dashboard. Never an empty list that hides
// work: WezTerm down and the other Mac unreachable are states, and the other Mac's chats are read-only.

const chat = (over = {}) => ({ mac: 'macbook-pro', pane: 16, ticket: 1064, repo: 'G-Eskayo/marvin', state: 'working',
  title: '◐ chat list', unknown: false, cwd: '/wt/x', socket: '/s/gui-sock-1', tty: 'ttys004', ...over })

const local = (out) => async () => out

describe('this Mac', () => {
  it('lists its chats with focus and send allowed', async () => {
    const read = createChatsReader({ listLocal: local({ wezterm: true, chats: [chat()] }), peers: () => [] })
    const { macs } = await read()
    expect(macs[0]).toMatchObject({ here: true, status: 'ok' })
    expect(macs[0].chats[0]).toMatchObject({ pane: 16, ticket: 1064, state: 'working', canFocus: true, canSend: true })
  })

  it('says WezTerm is not running instead of an empty list', async () => {
    const read = createChatsReader({ listLocal: local({ wezterm: false, chats: [] }), peers: () => [] })
    expect((await read()).macs[0].status).toBe('wezterm-down')
  })

  it('a chat whose WezTerm did not answer is shown but not focusable', async () => {
    const read = createChatsReader({ listLocal: local({ wezterm: true, chats: [chat({ unknown: true })] }), peers: () => [] })
    expect((await read()).macs[0].chats[0]).toMatchObject({ canFocus: false, canSend: false, state: 'unknown' })
  })

  it('a lister that fails is an error state, not a crash or an empty list', async () => {
    const read = createChatsReader({ listLocal: async () => { throw new Error('python missing') }, peers: () => [] })
    expect((await read()).macs[0]).toMatchObject({ here: true, status: 'error' })
  })

  it('parses the CLI answer and refuses garbage', () => {
    expect(parseLocal('{"wezterm": true, "chats": []}')).toEqual({ wezterm: true, chats: [] })
    expect(() => parseLocal('not json')).toThrow()
    expect(() => parseLocal('{"chats": "x"}')).toThrow()
    expect(parseLocal('noise from a hook\n{"wezterm": false, "chats": []}')).toEqual({ wezterm: false, chats: [] })
  })

  it('drops malformed rows and never passes the socket or tty to the renderer', async () => {
    const read = createChatsReader({ listLocal: local({ wezterm: true, chats: [chat(), 'junk', { pane: 'x' }, chat({ pane: -1 })] }), peers: () => [] })
    const rows = (await read()).macs[0].chats
    expect(rows.map((c) => c.pane)).toEqual([16])
    expect(rows[0].socket).toBeUndefined()
    expect(rows[0].tty).toBeUndefined()
  })
})

describe('the other Mac', () => {
  it('its chats are listed read-only', async () => {
    const read = createChatsReader({
      listLocal: local({ wezterm: true, chats: [] }),
      peers: () => [{ id: 'mac-mini-1', host: 'gils-mac-mini' }],
      fetchRemote: async () => ({ wezterm: true, chats: [chat({ mac: 'mac-mini-1', pane: 3 })] })
    })
    const mini = (await read()).macs.find((m) => m.id === 'mac-mini-1')
    expect(mini).toMatchObject({ here: false, status: 'ok' })
    expect(mini.chats[0]).toMatchObject({ pane: 3, canFocus: false, canSend: false })
  })

  it('an unreachable Mac is a state', async () => {
    const read = createChatsReader({ listLocal: local({ wezterm: true, chats: [] }), peers: () => [{ id: 'mini', host: 'm' }], fetchRemote: async () => null })
    expect((await read()).macs.find((m) => m.id === 'mini').status).toBe('unreachable')
  })

  it('its answer is cached briefly so the dashboard never hammers it', async () => {
    let calls = 0
    let now = 0
    const read = createChatsReader({ listLocal: local({ wezterm: true, chats: [] }), peers: () => [{ id: 'mini', host: 'm' }],
      fetchRemote: async () => { calls++; return { wezterm: true, chats: [] } }, clock: () => now })
    await read(); await read()
    now += 60_000
    await read()
    expect(calls).toBe(2)
  })

  it('oversized titles and odd states from the other Mac are cut down to size', async () => {
    const read = createChatsReader({ listLocal: local({ wezterm: true, chats: [] }), peers: () => [{ id: 'mini', host: 'm' }],
      fetchRemote: async () => ({ wezterm: true, chats: [chat({ title: 'x'.repeat(5000), state: '<script>' })] }) })
    const c = (await read()).macs.find((m) => m.id === 'mini').chats[0]
    expect(c.title.length).toBeLessThanOrEqual(120)
    expect(c.state).toBe('unknown')
  })
})

describe('fetchChatsFrom (the real HTTP read)', () => {
  const serve = (handler) => new Promise((resolve) => {
    const server = http.createServer(handler).listen(0, '127.0.0.1', () => resolve(server))
  })

  it('reads a peer that answers', async () => {
    const s = await serve((req, res) => res.end(JSON.stringify({ wezterm: true, chats: [chat()] })))
    const got = await fetchChatsFrom('127.0.0.1', { port: s.address().port })
    s.close()
    expect(got.chats).toHaveLength(1)
  })

  it('a peer that hangs times out to null', async () => {
    const s = await serve(() => {})
    const got = await fetchChatsFrom('127.0.0.1', { port: s.address().port, timeoutMs: 200 })
    s.close()
    expect(got).toBeNull()
  })

  it('a peer that answers garbage or an error is null', async () => {
    const bad = await serve((req, res) => res.end('nope'))
    const err = await serve((req, res) => { res.statusCode = 500; res.end('{}') })
    expect(await fetchChatsFrom('127.0.0.1', { port: bad.address().port })).toBeNull()
    expect(await fetchChatsFrom('127.0.0.1', { port: err.address().port })).toBeNull()
    bad.close(); err.close()
  })
})

describe('sending into a chat (marvin#1067)', async () => {
  const { createChatSender } = await import('../electron/main/chat_tabs.js')
  const MAIN = { id: 'main' }
  const SHOW = { id: 'show-window' }
  const ID = 'a'.repeat(16)
  const macs = (over = {}) => async () => ({ macs: [
    { id: 'this-mac', here: true, status: 'ok', chats: [{ id: ID, pane: 16, canSend: true, ...over }] },
    { id: 'mini', here: false, status: 'ok', chats: [{ id: 'b'.repeat(16), pane: 3, canSend: false }] }
  ] })
  const fakeRun = (answer, seen) => (cmd, args, opts, cb) => {
    const child = { stdin: { end: (s) => { seen.stdin = s; seen.args = args; setTimeout(() => cb(null, answer), 0) } } }
    return child
  }

  it('the main window can send to a chat on this Mac; the text travels on stdin, not the command line', async () => {
    const seen = {}
    const send = createChatSender({ isMainWindow: (s) => s === MAIN, readChats: macs(), run: fakeRun('{"ok": true}', seen) })
    expect(await send(MAIN, { id: ID, text: 'Yes, everywhere' })).toEqual({ ok: true })
    expect(JSON.parse(seen.stdin)).toEqual({ id: ID, text: 'Yes, everywhere' })
    expect(seen.args.join(' ')).not.toContain('everywhere')
  })

  it('any other window is refused before anything runs', async () => {
    const send = createChatSender({ isMainWindow: (s) => s === MAIN, readChats: macs(), run: () => { throw new Error('must not run') } })
    expect((await send(SHOW, { id: ID, text: 'y' })).ok).toBe(false)
  })

  it('the other Mac, an unknown id and a chat that can\'t take it are refused', async () => {
    const send = createChatSender({ isMainWindow: () => true, readChats: macs({ canSend: false }), run: () => { throw new Error('must not run') } })
    expect((await send(MAIN, { id: 'b'.repeat(16), text: 'y' })).ok).toBe(false)
    expect((await send(MAIN, { id: 'nope', text: 'y' })).ok).toBe(false)
    expect((await send(MAIN, { id: ID, text: 'y' })).ok).toBe(false)
  })

  it('malformed requests are refused', async () => {
    const send = createChatSender({ isMainWindow: () => true, readChats: macs(), run: () => { throw new Error('must not run') } })
    for (const r of [null, {}, { id: ID }, { id: 5, text: 'x' }, { id: ID, text: 7 }]) expect((await send(MAIN, r)).ok).toBe(false)
  })

  it('a sender that dies or answers garbage is a refusal, not a crash', async () => {
    const send = createChatSender({ isMainWindow: () => true, readChats: macs(), run: fakeRun('garbage', {}) })
    expect((await send(MAIN, { id: ID, text: 'x' })).ok).toBe(false)
  })
})

describe('focusing a chat (marvin#1067)', async () => {
  const { createChatFocuser } = await import('../electron/main/chat_tabs.js')
  const MAIN = { id: 'main' }
  const SHOW = { id: 'show-window' }
  const ID = 'a'.repeat(16)
  const macs = (over = {}) => async () => ({ macs: [
    { id: 'this-mac', here: true, status: 'ok', chats: [{ id: ID, pane: 16, canFocus: true, ...over }] },
    { id: 'mini', here: false, status: 'ok', chats: [{ id: 'b'.repeat(16), pane: 3, canFocus: false }] }
  ] })
  const fakeRun = (answer, seen) => (cmd, args, opts, cb) => {
    seen.cmd = cmd
    seen.args = args
    setTimeout(() => cb(null, answer), 0)
  }

  it('the main window can focus a chat on this Mac', async () => {
    const seen = {}
    const focus = createChatFocuser({ isMainWindow: (s) => s === MAIN, readChats: macs(), run: fakeRun('{"ok": true}', seen) })
    expect(await focus(MAIN, ID)).toEqual({ ok: true })
    expect(seen.args).toContain('focus')
    expect(seen.args).toContain('--id')
    expect(seen.args).toContain(ID)
  })

  it('any other window is refused before anything runs', async () => {
    const focus = createChatFocuser({ isMainWindow: (s) => s === MAIN, readChats: macs(), run: () => { throw new Error('must not run') } })
    expect((await focus(SHOW, ID)).ok).toBe(false)
  })

  it('the other Mac, an unknown id and a chat that can\'t focus are refused', async () => {
    const focus = createChatFocuser({ isMainWindow: () => true, readChats: macs({ canFocus: false }), run: () => { throw new Error('must not run') } })
    expect((await focus(MAIN, 'b'.repeat(16))).ok).toBe(false)
    expect((await focus(MAIN, 'nope')).ok).toBe(false)
    expect((await focus(MAIN, ID)).ok).toBe(false)
  })

  it('malformed ids are refused', async () => {
    const focus = createChatFocuser({ isMainWindow: () => true, readChats: macs(), run: () => { throw new Error('must not run') } })
    for (const id of [null, '', 'xyz', ID.slice(0, 15), 'z'.repeat(16)]) expect((await focus(MAIN, id)).ok).toBe(false)
  })

  it('a focuser that dies or answers garbage is a refusal, not a crash', async () => {
    const focus = createChatFocuser({ isMainWindow: () => true, readChats: macs(), run: fakeRun('garbage', {}) })
    expect((await focus(MAIN, ID)).ok).toBe(false)
  })

  it('the focus response includes why on failure, not error', async () => {
    const focus = createChatFocuser({ isMainWindow: () => true, readChats: macs(), run: fakeRun('{"ok": false, "why": "pane is gone"}', {}) })
    const result = await focus(MAIN, ID)
    expect(result).toEqual({ ok: false, why: 'pane is gone' })
    expect(result.error).toBeUndefined()
  })
})

describe('SessionsPanelView and SessionRow (marvin#1067)', async () => {
  const test_code = await import('../src/components/SessionsPanel.jsx')
  const { renderToStaticMarkup } = await import('react-dom/server')

  it('never returns null for data with Macs', async () => {
    const { SessionsPanelView } = test_code
    const data = {
      macs: [
        { id: 'mac1', here: true, status: 'ok', chats: [{ id: 'a'.repeat(16), pane: 1, state: 'working', title: 'Chat 1', canFocus: true }] }
      ]
    }
    expect(SessionsPanelView({ data, onFocus: () => {}, onOpenTicket: () => {} })).not.toBeNull()
  })

  it('shows Macs with error status even if they have no chats', async () => {
    const { SessionsPanelView } = test_code
    const data = {
      macs: [
        { id: 'mac1', here: true, status: 'ok', chats: [] },
        { id: 'mini', here: false, status: 'unreachable', chats: [] }
      ]
    }
    const result = SessionsPanelView({ data, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result).not.toBeNull()
    const html = renderToStaticMarkup(result)
    expect(html).toContain('mac1')
    expect(html).toContain('mini')
    expect(html).toContain('unreachable')
  })

  it('renders an error message when data is null or macs is null', async () => {
    const { SessionsPanelView } = test_code
    const result1 = SessionsPanelView({ data: null, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result1).not.toBeNull()
    const html1 = renderToStaticMarkup(result1)
    expect(html1).toContain('Unable to load chat sessions')

    const result2 = SessionsPanelView({ data: { macs: null }, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result2).not.toBeNull()
    const html2 = renderToStaticMarkup(result2)
    expect(html2).toContain('Unable to load chat sessions')
  })

  it('renders an empty state message when macs array is empty', async () => {
    const { SessionsPanelView } = test_code
    const result = SessionsPanelView({ data: { macs: [] }, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result).not.toBeNull()
    const html = renderToStaticMarkup(result)
    expect(html).toContain('No machines found')
  })

  it('renders an error Mac with no chats and shows its status', async () => {
    const { SessionsPanelView } = test_code
    const data = {
      macs: [
        { id: 'mini', here: false, status: 'error', chats: [] }
      ]
    }
    const result = SessionsPanelView({ data, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result).not.toBeNull()
    const html = renderToStaticMarkup(result)
    expect(html).toContain('mini')
    expect(html).toContain('error')
  })

  it('renders all Macs when no chats exist on any Mac', async () => {
    const { SessionsPanelView } = test_code
    const data = {
      macs: [
        { id: 'macbook', here: true, status: 'ok', chats: [] },
        { id: 'mini', here: false, status: 'unreachable', chats: [] }
      ]
    }
    const result = SessionsPanelView({ data, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result).not.toBeNull()
    const html = renderToStaticMarkup(result)
    expect(html).toContain('mini')
    expect(html).toContain('macbook')
  })

  it('renders all Macs with chats plus any error Macs', async () => {
    const { SessionsPanelView } = test_code
    const data = {
      macs: [
        { id: 'macbook', here: true, status: 'ok', chats: [{ id: 'a'.repeat(16), pane: 1, state: 'working', title: 'Chat', canFocus: true }] },
        { id: 'mini', here: false, status: 'unreachable', chats: [] }
      ]
    }
    const result = SessionsPanelView({ data, onFocus: () => {}, onOpenTicket: () => {} })
    expect(result).not.toBeNull()
    const html = renderToStaticMarkup(result)
    expect(html).toContain('macbook')
    expect(html).toContain('mini')
  })
})
