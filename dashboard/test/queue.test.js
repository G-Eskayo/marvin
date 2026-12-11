import { describe, it, expect } from 'vitest'
import { getQueue, clearQueueCache } from '../electron/main/queue.js'
import { describeQueueRow } from '../src/components/NextUpQueue.jsx'

describe('getQueue', () => {
  it('returns the rows, caches, and reports a failed read as an error (never as an empty queue)', async () => {
    clearQueueCache()
    let calls = 0
    const run = async () => { calls++; return '{"queue":[{"position":1,"number":5}],"running":[{"number":9,"machine":"mac-mini-1"}]}' }
    expect(await getQueue({ run, now: 1000 })).toEqual({ queue: [{ position: 1, number: 5 }], running: [{ number: 9, machine: 'mac-mini-1' }], held: [], error: null })
    await getQueue({ run, now: 20000 })
    expect(calls).toBe(1)
    clearQueueCache()
    const bad = await getQueue({ run: async () => { throw new Error('gh down') }, now: 1000 })
    expect(bad.queue).toEqual([])
    expect(bad.running).toEqual([])
    expect(bad.held).toEqual([])
    expect(bad.error).toMatch(/gh down/)
  })

  it('test 23: passes through held field when present in Python output', async () => {
    clearQueueCache()
    const withHeld = '{"queue":[{"position":1,"number":5}],"running":[],"held":[{"number":100,"title":"held","repo":"o/a","reason":"Overlaps pr #50","waitsFor":{"type":"pr","number":50}}]}'
    const result = await getQueue({ run: async () => withHeld, now: 1000 })
    expect(result.held).toHaveLength(1)
    expect(result.held[0].number).toBe(100)
    expect(result.held[0].waitsFor.type).toBe('pr')
  })

  it('test 23: defaults held to empty array when missing from Python output (back-compat)', async () => {
    clearQueueCache()
    const noHeld = '{"queue":[{"position":1,"number":5}],"running":[]}'
    const result = await getQueue({ run: async () => noHeld, now: 1000 })
    expect(result.held).toEqual([])
  })

  it('malformed output or errors return empty queue with error flag, not throwing', async () => {
    clearQueueCache()
    // Malformed JSON: getQueue should not throw, but return error
    const malformed = await getQueue({ run: async () => 'not valid json', now: 1000 })
    expect(malformed.queue).toEqual([])
    expect(malformed.running).toEqual([])
    expect(malformed.error).toMatch(/Could not read/)

    // Network error: should also not throw
    clearQueueCache()
    const networkError = await getQueue({ run: async () => { throw new Error('network timeout') }, now: 1000 })
    expect(networkError.queue).toEqual([])
    expect(networkError.running).toEqual([])
    expect(networkError.error).toMatch(/network timeout/)
  })
})

describe('describeQueueRow', () => {
  it('pairs the number with its title, marks the first row, shows priority and machines', () => {
    const v = describeQueueRow({ position: 1, repo: 'o/clarity', project: 'clarity', number: 36, title: 'Speech languages', priority: 'p1', machines: ['mac-mini-1', 'macbook-pro-1'] })
    expect(v).toMatchObject({ key: 'o/clarity#36', next: true, label: 'clarity #36 Speech languages', priority: 'P1', machines: 'mac-mini-1, macbook-pro-1' })
  })
  it('later rows are not next; no priority and no machines read plainly', () => {
    expect(describeQueueRow({ position: 2, repo: 'o/a', project: 'a', number: 1, title: 't', priority: null, machines: [] })).toMatchObject({ next: false, priority: null, machines: 'any machine' })
  })
})
