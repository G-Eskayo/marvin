import { describe, it, expect, beforeEach } from 'vitest'
import { mkdtempSync, mkdirSync, writeFileSync } from 'fs'
import { createHash } from 'crypto'
import os from 'os'
import path from 'path'
import { createProjectsSkill } from '../mobile-backend/voice_projects.js'
import { createInstantSkills } from '../mobile-backend/voice_instant.js'

// "How are my projects going", answered from this machine's own files, with no model (marvin#1869).
// Names here are made up: this repo is public.
const NOW = Date.UTC(2026, 11, 27, 18, 0)
const MAC = 'mini'
const id = (socket, pane) => createHash('sha256').update(`${MAC}|${socket}|${pane}`).digest('hex').slice(0, 16)

let home
const logs = () => path.join(home, '.claude', 'logs')
const sat = () => path.join(home, '.local', 'share', 'marvin-satellite')
const put = (dir, name, value) => { mkdirSync(dir, { recursive: true }); writeFileSync(path.join(dir, name), typeof value === 'string' ? value : JSON.stringify(value)) }

function chats(list) {
  const recs = {}
  const talk = {}
  for (const [i, c] of list.entries()) {
    recs[`${MAC}|/s|${i}`] = { mac: MAC, socket: '/s', pane: i, tty: `ttys00${i}`, state: c.state, waiting_for: c.waiting_for ?? null, state_at: NOW / 1000 - 60, cwd: '/w', branch: c.branch ?? null }
    if (c.name) talk[id('/s', i)] = { name: c.name, about: c.about || '' }
  }
  put(logs(), 'sessions-active.json', { chats: recs })
  put(sat(), 'talk.json', { chat: Object.keys(talk)[0] ?? null, at: NOW / 1000, chats: talk })
}

const pr = (n, title) => ({ number: n, title, headRefName: `b${n}`, body: '' })
const feed = (prs) => put(logs(), 'github-feed.json', { repos: { 'acme/tools': { prs: { value: prs } } } })
const queue = (items, failed = {}) => put(logs(), 'merge-queue.json', { repos: { 'acme/tools': { items, failed, lastMerged: null } } })
const item = (n, extra = {}) => ({ url: `https://github.com/acme/tools/pull/${n}`, number: n, approvedAt: NOW - 1000, by: 'you', ...extra })
const inflight = (value) => put(logs(), 'merge-inflight.json', value)

const skill = () => createProjectsSkill({ home, now: () => NOW, mac: MAC })
const ask = async (text) => (await skill().answer(text))?.speech
const sentences = (s) => s.split(/(?<=[.?!])\s+/).filter(Boolean)

beforeEach(() => {
  home = mkdtempSync(path.join(os.tmpdir(), 'voice-projects-'))
  feed([pr(41, 'Garden: water the beds earlier (ticket 41)'), pr(77, 'Car: tyre pressure warning on a cold start #77'), pr(90, 'Shed: new roof')])
})

describe('which questions it takes', () => {
  it.each(['how are my projects going', 'Hey Marvin, how are my projects going?', 'how is my work going', "what's each chat doing",
    'what are my chats doing', "what's waiting on me", 'what needs me', 'project status'])('takes "%s"', (q) => {
    expect(skill().takes(q)).toBe(true)
  })
  it.each(['how are my projects going in the garden repo', 'what is the weather', 'start a project', 'merge the tyres change',
    'how is the garden going', ''])('leaves "%s" to the normal route', (q) => {
    expect(skill().takes(q)).toBe(false)
  })
  it('is reached through the instant skills, before any model', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([])
    inflight({})
    const instant = createInstantSkills({ now: () => NOW, weather: async () => null, timers: { running: () => [], pending: () => [] }, projects: skill() })
    expect(instant.takes({ text: 'how are my projects going' })).toBe(true)
    expect(instant.complete({ text: 'how are my projects going' })).toBe(true)
    const got = await instant.answer({ text: 'how are my projects going' })
    expect(got.skill).toBe('projects')
  })
})

describe('the answer', () => {
  it('with an empty queue says nothing is merging', async () => {
    chats([{ name: 'garden', state: 'working' }, { name: 'car', state: 'your-turn' }])
    queue([])
    inflight({})
    const s = await ask('how are my projects going')
    expect(s).toMatch(/garden is working/i)
    expect(s).toMatch(/car is waiting for your next step/i)
    expect(s).toMatch(/nothing is merging, and the merge queue is empty/i)
  })

  it('names what is merging and what is queued by title, never by number', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([item(41), item(77), item(90)])
    inflight({ 'https://github.com/acme/tools/pull/41': { stage: 'tests', startedAt: NOW - 60000 } })
    const s = await ask('how are my projects going')
    expect(s).toMatch(/merging now: water the beds earlier/i)
    expect(s).toMatch(/two more are queued/i)
    expect(s).not.toMatch(/\d/)
    expect(s).not.toMatch(/#|ticket|pull/i)
  })

  it('says a held item is on hold', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([item(41), item(77, { hold: { code: 'IMAGES_STALE', reason: 'the images are old', until: 'head' } })])
    inflight({})
    const s = await ask('how are my projects going')
    expect(s).toMatch(/two approved changes are queued, one of them on hold/i)
    expect(s).toMatch(/on hold: tyre pressure warning on a cold start/i)
  })

  it('says a chat at a permission prompt needs Gil at the keyboard', async () => {
    chats([{ name: 'garden', state: 'waiting', waiting_for: 'permission' }, { name: 'car', state: 'working' }])
    queue([])
    inflight({})
    const s = await ask('how are my projects going')
    expect(s).toMatch(/garden needs you at the keyboard/i)
    expect(await ask("what's waiting on me")).toMatch(/garden needs you at the keyboard/i)
  })

  it('never says something is merging when the queue files are missing', async () => {
    chats([{ name: 'garden', state: 'working' }])
    const s = await ask('how are my projects going')
    expect(s).toMatch(/can't see the merge queue/i)
    expect(s).not.toMatch(/merging now|queue is empty|nothing is merging/i)
  })

  it.each(['{"repos": {"acme/tools": {"items": [', '', 'null', '[]', '{"repos": 3}'])('never guesses from a half-written queue file: %s', async (junk) => {
    chats([{ name: 'garden', state: 'working' }])
    put(logs(), 'merge-queue.json', junk)
    inflight({})
    const s = await ask('how are my projects going')
    expect(s).toMatch(/couldn't read the merge queue/i)
    expect(s).not.toMatch(/queue is empty|queued/i)
  })

  it('never says something is merging from a half-written in-flight file', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([item(41)])
    put(logs(), 'merge-inflight.json', '{"https://github.com/acme/tools/pull/41": {"stage": "te')
    const s = await ask('how are my projects going')
    expect(s).not.toMatch(/merging now|nothing is merging/i)
    expect(s).toMatch(/one approved change is queued/i)
  })

  it('a leftover in-flight entry from hours ago is not merging now', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([item(41)])
    inflight({ 'https://github.com/acme/tools/pull/41': { stage: 'tests', startedAt: NOW - 5 * 3600 * 1000 } })
    expect(await ask('how are my projects going')).not.toMatch(/merging now/i)
  })

  it('reads the files at the moment it is asked', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([])
    inflight({})
    const s = skill()
    expect((await s.answer('how are my projects going')).speech).toMatch(/queue is empty/i)
    queue([item(90)])
    inflight({ 'https://github.com/acme/tools/pull/90': { stage: 'merge', startedAt: NOW - 1000 } })
    expect((await s.answer('how are my projects going')).speech).toMatch(/merging now: new roof/i)
  })

  it('a queued change with no known title is still not a number', async () => {
    chats([{ name: 'garden', state: 'working' }])
    queue([item(555)])
    inflight({ 'https://github.com/acme/tools/pull/555': { stage: 'tests', startedAt: NOW - 1000 } })
    const s = await ask('how are my projects going')
    expect(s).toMatch(/merging now: one of your changes/i)
    expect(s).not.toMatch(/\d/)
  })

  it('is at most three sentences, even with many chats and a long queue', async () => {
    chats(Array.from({ length: 12 }, (_, i) => ({ name: `project ${'abcdefghijkl'[i]}`, state: ['working', 'your-turn', 'waiting'][i % 3], waiting_for: 'question' })))
    queue(Array.from({ length: 12 }, (_, i) => item(100 + i, i % 4 ? {} : { hold: { code: 'X', reason: 'r' } })))
    inflight({})
    const s = await ask('how are my projects going')
    expect(sentences(s).length).toBeLessThanOrEqual(3)
    expect(s).toMatch(/more/)
  })

  it('with no chats and nothing queued says so plainly', async () => {
    queue([])
    inflight({})
    const s = await ask('how are my projects going')
    expect(s).toMatch(/no chats are open/i)
  })

  it("what's each chat doing says what each is about", async () => {
    chats([{ name: 'garden', about: 'watering the beds earlier in the day', state: 'working' }])
    expect(await ask("what's each chat doing")).toMatch(/garden is working, on watering the beds earlier/i)
  })

  it('a chat with no name is called by its branch, or as a chat', async () => {
    chats([{ state: 'working', branch: 'garden/raised-beds' }, { state: 'working' }])
    const s = await ask("what's each chat doing")
    expect(s).toMatch(/raised beds/i)
    expect(s).not.toMatch(/\//)
  })

  it('a damaged session file still answers about the queue', async () => {
    put(logs(), 'sessions-active.json', '{nope')
    queue([])
    inflight({})
    const s = await ask('how are my projects going')
    expect(s).toMatch(/queue is empty/i)
    expect(s).toMatch(/couldn't see your chats/i)
  })

  it('answers well inside two seconds from a big queue and feed', async () => {
    feed(Array.from({ length: 3000 }, (_, i) => pr(i, `Change number ${i}: something long `.repeat(5))))
    chats(Array.from({ length: 20 }, () => ({ state: 'working' })))
    queue(Array.from({ length: 500 }, (_, i) => item(i)))
    inflight({})
    const t0 = performance.now()
    await ask('how are my projects going')
    expect(performance.now() - t0).toBeLessThan(2000)
  })

  it('mentions what it is holding for a busy chat', async () => {
    chats([{ name: 'car', state: 'working' }])
    put(sat(), 'held.json', { chats: { [id('/s', 0)]: { name: 'car', lines: ['check the spare'] } } })
    queue([])
    inflight({})
    expect(await ask("what's waiting on me")).toMatch(/holding what you said for car/i)
  })
})
