import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, rmSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { createInstantSkills, normalise, parseDuration, parseWeather, sayDuration } from '../mobile-backend/voice_instant.js'
import { createTimerStore } from '../mobile-backend/voice_timers.js'

let dir, clock, timers, asked, skills
const T0 = new Date(2026, 11, 21, 0, 35).getTime()
beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), 'instant-'))
  clock = T0
  asked = []
  timers = createTimerStore({ path: path.join(dir, 't.json'), now: () => clock })
  skills = createInstantSkills({ now: () => clock, timers, weather: async (p) => { asked.push(p); throw new Error('offline') } })
})
afterEach(() => rmSync(dir, { recursive: true, force: true }))
const say = async (text, canRing = true) => (await skills.answer({ text, device: 'dot', canRing }))?.speech ?? null

describe('time and date', () => {
  it.each(['What time is it?', "Hey Marvin, what's the time?", 'Can you tell me what time it is, please?', 'What is the time right now?', 'Do you have the time?'])('%s', async (q) => {
    expect(await say(q)).toBe("It's 12:35 AM.")
    clock += 11 * 60000
    expect(await say(q)).toBe("It's 12:46 AM.")
  })
  it.each(["What's today's date?", 'What day is it?', "What's the date today?", 'what day of the week is it'])('%s', async (q) => {
    expect(await say(q)).toBe("It's Monday, December 21.")
  })
  it.each(['What time is it in Tokyo?', 'What time is my meeting?', 'What time is it and what is the weather', 'What day is Christmas?', 'Time flies', '', '???'])('leaves "%s" to a brain', async (q) => {
    expect(await say(q)).toBeNull()
  })
})

describe('durations', () => {
  it.each([['5 minutes', 300], ['five minutes', 300], ['twenty five minutes', 1500], ['90 seconds', 90], ['an hour', 3600],
    ['an hour and a half', 5400], ['one and a half hours', 5400], ['1 hour and 20 minutes', 4800], ['half an hour', 1800],
    ['a minute and 30 seconds', 90], ['a quarter of an hour', 900], ['fourteen minutes', 840], ['two hours', 7200]])('%s', (s, n) => {
    expect(parseDuration(s)).toBe(n)
  })
  it.each(['', 'five', 'a while', '5 minutes ago', 'minutes'])('refuses "%s"', (s) => expect(parseDuration(s)).toBeNull())
  it('says them', () => {
    expect([sayDuration(60), sayDuration(5400), sayDuration(3661)]).toEqual(['1 minute', '1 hour and 30 minutes', '1 hour, 1 minute and 1 second'])
  })
})

describe('timers', () => {
  it.each([['Set a timer for 5 minutes.', 300, null], ['Hey Marvin, can you set a five-minute timer?', 300, null],
    ['timer for ten minutes please', 600, null], ['Set a pasta timer for 10 minutes', 600, 'pasta'],
    ['Set a 10 minute pasta timer', 600, 'pasta'], ['Set a timer for 20 minutes for the laundry', 1200, 'laundry'],
    ['Start a timer for an hour and a half', 5400, null]])('%s', async (q, seconds, name) => {
    const r = await skills.answer({ text: q, device: 'dot', canRing: true })
    expect(r.timers).toHaveLength(1)
    expect(r.timers[0]).toMatchObject({ seconds, name, device: 'dot', endsAt: T0 + seconds * 1000 })
    expect(r.speech).toContain(sayDuration(seconds))
  })
  it('says how long is left, and which', async () => {
    await say('set a timer for 5 minutes')
    clock += 90000
    expect(await say('How much time is left?')).toBe('3 minutes and 30 seconds left.')
    await say('set a pasta timer for 10 minutes')
    expect(await say('How long is left on my pasta timer?')).toBe('10 minutes left on your pasta timer.')
    expect(await say('how much time is left on my timers')).toContain('and 10 minutes on your pasta timer')
  })
  it('asks which one to cancel rather than guess', async () => {
    await say('set a timer for 5 minutes')
    await say('set a pasta timer for 10 minutes')
    expect(await say('Cancel the timer')).toMatch(/^Which one\?/)
    expect(timers.running('dot')).toHaveLength(2)
    expect(await say('Cancel the pasta timer')).toBe('Cancelled your pasta timer.')
    expect(await say('stop the timer')).toBe('Cancelled your 5 minute timer.')
    expect(await say('cancel all timers')).toBe("You don't have any timers running.")
  })
  it('refuses a silly length and asks for a missing one', async () => {
    expect(await say('set a timer for 30 hours')).toMatch(/up to 24 hours/)
    expect(await say('set a timer for 0 minutes')).toMatch(/up to 24 hours/)
    expect(await say('set a timer')).toMatch(/^For how long/)
    expect(timers.pending('dot')).toEqual([])
  })
  it('is not offered on a device that cannot ring', async () => {
    expect(await say('set a timer for 5 minutes', false)).toBeNull()
  })
  it('leaves other questions about time left alone', async () => {
    expect(await say('how long is left')).toBeNull()
    expect(await say('how long is the drive to Denver')).toBeNull()
    expect(await say('cancel the meeting')).toBeNull()
  })
  it('keeps timers through a restart, per device, and drops ones long over', async () => {
    await say('set a timer for 5 minutes')
    const again = () => createTimerStore({ path: path.join(dir, 't.json'), now: () => clock })
    expect(again().pending('dot')).toHaveLength(1)
    expect(again().pending('kitchen')).toEqual([])
    clock += 6 * 60000
    expect(again().pending('dot')).toHaveLength(1) // just missed: still rings
    expect(again().running('dot')).toEqual([])
    clock += 10 * 60000
    expect(again().pending('dot')).toEqual([])
  })
  it('survives a damaged file, and only the device that owns a timer can clear it', () => {
    writeFileSync(path.join(dir, 'bad.json'), '{oops')
    const s = createTimerStore({ path: path.join(dir, 'bad.json'), now: () => clock })
    const t = s.create({ device: 'dot', seconds: 5 })
    expect(s.rang('kitchen', t.id)).toBe(false)
    expect(s.rang('dot', t.id)).toBe(true)
    expect(s.pending('dot')).toEqual([])
  })
})

describe('understanding a weather question', () => {
  it.each([
    ["What's the weather in Aurora today?", 'weather', 'today', 'aurora'], ["What's the weather?", 'weather', 'today', null],
    ["What's the weather going to be like tomorrow in Fort Collins", 'weather', 'tomorrow', 'fort collins'],
    ['How cold is it outside?', 'weather', 'now', null], ['Will it rain tomorrow?', 'rain', 'tomorrow', null],
    ['Is it going to snow on Tuesday?', 'rain', 'tuesday', null], ['Is it raining right now', 'rain', 'now', null],
    ["What's the forecast for tonight?", 'weather', 'tonight', null], ['Do I need an umbrella today?', 'rain', 'today', null],
    ["what's the weather in Aurora, Colorado", 'weather', 'today', 'aurora colorado'], ['Is it raining?', 'rain', 'now', null]
  ])('%s', (q, about, day, place) => expect(parseWeather(normalise(q))).toEqual({ about, day, place }))
  it.each(["What's the weather this weekend?", 'What was the weather yesterday?', 'Should I bike to work given the weather?', 'weather balloon'])('leaves "%s" to a brain', (q) => {
    expect(parseWeather(normalise(q))).toBeNull()
  })
  it('falls through to a brain when the forecast cannot be had', async () => {
    expect(await say("What's the weather in Aurora?")).toBeNull()
    expect(asked).toEqual(['aurora'])
  })
})

describe('is it a whole question yet', () => {
  it.each([['What time is it', true], ['set a timer for 5 minutes', true], ["what's the weather today", true], ["what's the weather in aurora", true],
    ['cancel the timer', true], ["what's the weather", false], ['set a timer', false], ['set a timer for', false], ['what', false], ['', false],
    ['merge the pull request', false], ['cancel the meeting', false]])('%s: %s', (text, want) => {
    expect(skills.complete({ text, canRing: true })).toBe(want)
    expect(timers.pending('dot')).toEqual([]) // asking never sets one
  })
})
