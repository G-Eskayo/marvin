import { describe, it, expect, vi } from 'vitest'
import { createProactiveDelivery } from '../mobile-backend/proactive_delivery.js'

describe('createProactiveDelivery', () => {
  it('requires all configuration options', () => {
    expect(() => createProactiveDelivery({})).toThrow('threadStore, apnsSender, and loadDeviceTokens are required')
    expect(() => createProactiveDelivery({ threadStore: {} })).toThrow()
  })

  it('appends message to thread store only after at least one send succeeds', async () => {
    const appendedMessages = []
    const threadStore = {
      append: vi.fn((msg) => {
        appendedMessages.push(msg)
        return { id: 'msg-1', ...msg }
      }),
      findByClientId: vi.fn(() => null)
    }
    const apnsSender = { send: vi.fn(() => Promise.resolve('sent')) }
    const loadDeviceTokens = vi.fn(() => ['a'.repeat(64), 'b'.repeat(64)])

    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens })

    await delivery.deliver({
      title: 'Test',
      body: 'Body',
      collapseId: 'collapse-1'
    })

    expect(appendedMessages).toHaveLength(1)
    expect(appendedMessages[0]).toMatchObject({
      source: 'proactive',
      role: 'assistant',
      text: expect.stringContaining('Test'),
      clientId: 'collapse-1'
    })
  })

  it('does not append to thread store if all sends fail', async () => {
    const threadStore = {
      append: vi.fn((msg) => ({ id: 'msg-1', ...msg })),
      findByClientId: vi.fn(() => null)
    }
    const apnsSender = {
      send: vi.fn(() => Promise.reject(new Error('Invalid token')))
    }
    const loadDeviceTokens = vi.fn(() => ['a'.repeat(64), 'b'.repeat(64)])

    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens })

    const result = await delivery.deliver({
      title: 'Test',
      body: 'Body'
    })

    expect(result.sent).toBe(0)
    expect(result.failed).toBe(2)
    expect(threadStore.append).not.toHaveBeenCalled()
    expect(result.messageId).toBeUndefined()
  })

  it('fan-outs to all registered tokens', async () => {
    const threadStore = {
      append: vi.fn((msg) => ({ id: 'msg-1', ...msg })),
      findByClientId: vi.fn(() => null)
    }
    const sentTokens = []
    const apnsSender = {
      send: vi.fn((opts) => {
        sentTokens.push(opts.deviceToken)
        return Promise.resolve('sent')
      })
    }
    const tokens = ['a'.repeat(64), 'b'.repeat(64), 'c'.repeat(64)]
    const loadDeviceTokens = vi.fn(() => tokens)

    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens })

    const result = await delivery.deliver({
      title: 'Test',
      body: 'Body'
    })

    expect(result.sent).toBe(3)
    expect(result.failed).toBe(0)
    expect(sentTokens).toEqual(tokens)
  })

  it('isolates per-token failures', async () => {
    const threadStore = {
      append: vi.fn((msg) => ({ id: 'msg-1', ...msg })),
      findByClientId: vi.fn(() => null)
    }
    const apnsSender = {
      send: vi.fn((opts) => {
        if (opts.deviceToken.endsWith('ff')) {
          return Promise.reject(new Error('Invalid token'))
        }
        return Promise.resolve('sent')
      })
    }
    const tokens = ['a'.repeat(64), 'b'.repeat(63) + 'ff', 'c'.repeat(64)]
    const loadDeviceTokens = vi.fn(() => tokens)

    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens })

    const result = await delivery.deliver({
      title: 'Test',
      body: 'Body'
    })

    expect(result.sent).toBe(2)
    expect(result.failed).toBe(1)
    expect(result.results).toHaveLength(3)
    expect(result.results.filter(r => r.status === 'failed')).toHaveLength(1)
  })

  it('truncates title and body', async () => {
    const threadStore = {
      append: vi.fn((msg) => ({ id: 'msg-1', ...msg })),
      findByClientId: vi.fn(() => null)
    }
    const sentMessages = []
    const apnsSender = {
      send: vi.fn((opts) => {
        sentMessages.push(opts)
        return Promise.resolve('sent')
      })
    }
    const loadDeviceTokens = vi.fn(() => ['a'.repeat(64)])

    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens })

    await delivery.deliver({
      title: 'x'.repeat(300),
      body: 'y'.repeat(300)
    })

    expect(sentMessages[0].title).toHaveLength(200)
    expect(sentMessages[0].body).toHaveLength(200)
  })

  // #162 review: one delivery per collapseId, ever, read from the thread store (no window, survives a restart)
  function memoryStore() {
    const messages = []
    return {
      messages,
      append: vi.fn((msg) => { const m = { id: `msg-${messages.length + 1}`, ...msg }; messages.push(m); return m }),
      findByClientId: vi.fn((id) => messages.find(m => m.clientId === id) || null)
    }
  }

  it('a repeat collapseId is deduplicated, however long after', async () => {
    vi.useFakeTimers()
    try {
      const threadStore = memoryStore()
      const apnsSender = { send: vi.fn(() => Promise.resolve('sent')) }
      const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens: () => ['a'.repeat(64)] })
      const first = await delivery.deliver({ title: 'T', body: 'B', collapseId: 'c-1' })
      expect(first.sent).toBe(1)
      vi.advanceTimersByTime(60 * 60 * 1000)
      const again = await delivery.deliver({ title: 'T', body: 'B', collapseId: 'c-1' })
      expect(again).toMatchObject({ sent: 0, deduplicated: true, messageId: first.messageId })
      expect(apnsSender.send).toHaveBeenCalledTimes(1)
      expect(threadStore.messages).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('a retry after a restart (a new delivery, same store) is deduplicated too', async () => {
    const threadStore = memoryStore()
    const apnsSender = { send: vi.fn(() => Promise.resolve('sent')) }
    const opts = { threadStore, apnsSender, loadDeviceTokens: () => ['a'.repeat(64)] }
    await createProactiveDelivery(opts).deliver({ title: 'T', body: 'B', collapseId: 'c-1' })
    const after = await createProactiveDelivery(opts).deliver({ title: 'T', body: 'B', collapseId: 'c-1' })
    expect(after.deduplicated).toBe(true)
    expect(apnsSender.send).toHaveBeenCalledTimes(1)
    expect(threadStore.messages).toHaveLength(1)
  })

  it('without a collapseId every message is delivered', async () => {
    const threadStore = memoryStore()
    const apnsSender = { send: vi.fn(() => Promise.resolve('sent')) }
    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens: () => ['a'.repeat(64)] })
    await delivery.deliver({ title: 'T', body: 'B' })
    await delivery.deliver({ title: 'T', body: 'B' })
    expect(apnsSender.send).toHaveBeenCalledTimes(2)
  })

  it('returns empty result if no tokens are registered', async () => {
    const threadStore = {
      append: vi.fn((msg) => ({ id: 'msg-1', ...msg })),
      findByClientId: vi.fn(() => null)
    }
    const apnsSender = { send: vi.fn(() => Promise.resolve('sent')) }
    const loadDeviceTokens = vi.fn(() => [])

    const delivery = createProactiveDelivery({ threadStore, apnsSender, loadDeviceTokens })

    const result = await delivery.deliver({
      title: 'Test',
      body: 'Body'
    })

    expect(result.sent).toBe(0)
    expect(result.failed).toBe(0)
    expect(result.results).toEqual([])
  })
})
