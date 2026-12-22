import { describe, it, expect, beforeEach } from 'vitest'
import { mkdtempSync, writeFileSync } from 'fs'
import os from 'os'
import path from 'path'
import { createCalendarSkill } from '../mobile-backend/voice_calendar.js'
import { createInstantSkills } from '../mobile-backend/voice_instant.js'

// Monday 2026-12-21, 2:00 PM local time.
const NOW = new Date(2026, 11, 21, 14, 0).getTime()
const at = (day, h, m = 0) => new Date(2026, 11, day, h, m).getTime() / 1000
const HOUR = 3600

// Follows config/calendar-app/main.swift: ids name a series, a date is found by id + start, people and read-only refuse.
function fakeCalendar(events = []) {
  const all = events.map((e, i) => ({ id: `e${i}`, allDay: false, repeats: false, people: false, writable: true, end: e.start + HOUR, ...e }))
  const asked = []
  let n = 100
  const call = async (r) => {
    asked.push(r)
    if (call.fail) return { ok: false, code: call.fail }
    if (r.op === 'list') return { ok: true, events: all.filter((e) => e.end > r.from && e.start < r.to).sort((a, b) => a.start - b.start).map((e) => ({ ...e })) }
    if (r.op === 'add') { const e = { id: `n${n++}`, title: r.title, start: r.start, end: r.end, allDay: false, repeats: false, people: false, writable: true }; all.push(e); return { ok: true, event: { ...e } } }
    const e = all.find((x) => x.id === r.id && x.start === r.start)
    if (!e) return { ok: false, code: 'not-found' }
    if (e.people) return { ok: false, code: 'has-people' }
    if (!e.writable) return { ok: false, code: 'read-only' }
    if (r.op === 'move') { e.start = r.newStart; e.end = r.newEnd; return { ok: true, event: { ...e } } }
    if (r.op === 'remove') { if (r.title !== e.title) return { ok: false, code: 'not-found' }; all.splice(all.indexOf(e), 1); return { ok: true, removed: true } }
  }
  return { call, asked, all, changes: () => asked.filter((r) => r.op !== 'list') }
}

let undoPath, clock
beforeEach(() => { undoPath = path.join(mkdtempSync(path.join(os.tmpdir(), 'cal-')), 'undo.json'); clock = NOW })
const skill = (cal) => createCalendarSkill({ calendar: cal.call, now: () => clock, undoPath })
const say = async (cal, text) => (await skill(cal).answer(text))?.speech ?? null

describe('adding', () => {
  it.each([
    ['Put gym on my calendar tomorrow at 5pm.', 'Gym', at(22, 17), HOUR],
    ['Can you add dinner with Noah to my calendar on Friday at 7?', 'Dinner with Noah', at(25, 19), HOUR],
    ['Schedule a dentist appointment for January 4th at 9:30 a.m.', 'Dentist appointment', new Date(2027, 0, 4, 9, 30).getTime() / 1000, HOUR],
    ['add to my calendar call the bank tomorrow at ten', 'Call the bank', at(22, 10), HOUR],
    ['Put a walk on my calendar tonight at eight thirty for half an hour', 'Walk', at(21, 20, 30), HOUR / 2],
    ['Schedule laundry at 4', 'Laundry', at(21, 16), HOUR],
    ['Schedule laundry at noon', 'Laundry', at(22, 12), HOUR],
    ['put stretching on my calendar at 9 in the morning tomorrow for 45 minutes', 'Stretching', at(22, 9), 2700],
    ['Add to my calendar: pay rent, on the first at 9 am', 'Pay rent', new Date(2027, 0, 1, 9).getTime() / 1000, HOUR],
    ['put taxes on my calendar the twenty third at 6', 'Taxes', at(23, 18), HOUR],
    ['put gym on my calendar tomorrow from 5 to 6:30', 'Gym', at(22, 17), 5400],
    ['put a shift on my calendar tomorrow from 11 to 2', 'Shift', at(22, 11), 3 * HOUR],
    ['add leg day to my calendar Wednesday at quarter to six', 'Leg day', at(23, 17, 45), HOUR]
  ])('%s', async (text, title, start, long) => {
    const cal = fakeCalendar()
    const speech = await say(cal, text)
    expect(cal.changes()).toEqual([{ op: 'add', title, start, end: start + long }])
    expect(speech).toContain(title)
  })

  it('says the day and time back, so a misheard one is caught', async () => {
    expect(await say(fakeCalendar(), 'put gym on my calendar tomorrow at five')).toBe('Gym is on your calendar for tomorrow at 5 PM. Say undo if that\'s wrong.')
  })
  it('mentions what it overlaps', async () => {
    const cal = fakeCalendar([{ title: 'Dentist', start: at(22, 17) }])
    expect(await say(cal, 'put gym on my calendar tomorrow at 5:30 pm')).toMatch(/overlaps Dentist/)
  })
  it('the same thing said twice is added once', async () => {
    const cal = fakeCalendar()
    await say(cal, 'put gym on my calendar tomorrow at 5')
    expect(await say(cal, 'put gym on my calendar tomorrow at 5')).toMatch(/already/)
    expect(cal.changes()).toHaveLength(1)
  })
  it('without a time it asks, and changes nothing', async () => {
    const cal = fakeCalendar()
    expect(await say(cal, 'put gym on my calendar tomorrow')).toMatch(/what time/i)
    expect(cal.changes()).toEqual([])
  })
  it('a time already gone, or "next Friday", is asked about, never guessed', async () => {
    const cal = fakeCalendar()
    expect(await say(cal, 'put gym on my calendar today at 9 am')).toMatch(/already passed/)
    expect(await say(cal, 'put gym on my calendar next friday at 5')).toMatch(/this Friday|the 25th/)
    expect(cal.changes()).toEqual([])
  })
  it('a day it could not place is asked about, never left in the title on the wrong date', async () => {
    const cal = fakeCalendar()
    for (const t of ['put gym on my calendar friday or saturday at 5', 'put gym on my calendar next week at 5', 'put gym tomorrow and lunch on my calendar at noon']) {
      expect(await say(cal, t), t).toMatch(/didn't catch the day/)
    }
    expect(cal.changes()).toEqual([])
  })
  it('a date or time that does not exist changes nothing', async () => {
    const cal = fakeCalendar()
    for (const t of ['put gym on my calendar february 30th at 5', 'put gym on my calendar tomorrow at 27', 'put gym on my calendar tomorrow at 5 75 pm']) await say(cal, t)
    expect(cal.changes()).toEqual([])
  })
})

describe('moving', () => {
  const run = (extra = {}) => ({ title: 'Morning run', start: at(22, 10), ...extra })
  it.each([
    ['Move my run to six', at(22, 18)],
    ['move my run to 11 am', at(22, 11)],
    ['Can you move the run tomorrow to Wednesday?', at(23, 10)],
    ['reschedule my morning run to thursday at 7 am', at(24, 7)]
  ])('%s', async (text, to) => {
    const cal = fakeCalendar([run()])
    const speech = await say(cal, text)
    expect(cal.changes()).toEqual([{ op: 'move', id: 'e0', start: at(22, 10), newStart: to, newEnd: to + HOUR }])
    expect(speech).toMatch(/^Morning run is now /)
  })
  it('keeps the event\'s length', async () => {
    const cal = fakeCalendar([run({ end: at(22, 10) + 5400 })])
    await say(cal, 'move my run to 11 am')
    expect(cal.all[0].end - cal.all[0].start).toBe(5400)
  })
  it('two that fit on the same day: asks which, changes nothing', async () => {
    const cal = fakeCalendar([{ title: 'Workout', start: at(22, 10) }, { title: 'Workout, second chance', start: at(22, 17) }])
    expect(await say(cal, 'move my workout to six')).toMatch(/Which one/)
    expect(cal.changes()).toEqual([])
  })
  it('and its own time says which', async () => {
    const cal = fakeCalendar([{ title: 'Workout', start: at(22, 10) }, { title: 'Workout (second chance)', start: at(22, 17) }])
    await say(cal, 'move my 5 pm workout to six')
    await say(cal, 'move my workout at 10 to 11')
    expect(cal.changes().map((c) => [c.id, c.newStart])).toEqual([['e1', at(22, 18)], ['e0', at(22, 11)]])
    await say(cal, 'move my second chance to seven')
    expect(cal.changes().at(-1)).toMatchObject({ id: 'e1', newStart: at(22, 19) })
  })
  it('an event with other people on it is never touched by voice', async () => {
    const cal = fakeCalendar([run({ people: true })])
    expect(await say(cal, 'move my run to six')).toMatch(/other people/)
    expect(cal.changes()).toEqual([])
  })
  it('nothing by that name: says so', async () => {
    expect(await say(fakeCalendar([run()]), 'move my haircut to six')).toMatch(/can't find/)
  })
  it.each(['move ticket 1842 to done', 'move the button to the left', 'move on to the next thing', 'move that file to the outbox', 'change the color to blue'])('not about a time, so not ours: %s', async (t) => {
    const cal = fakeCalendar([run()])
    expect(await say(cal, t)).toBe(null)
    expect(cal.asked).toEqual([])
  })
})

describe('work talk that only looks like a calendar request', () => {
  it.each(['push the release to friday', 'shift the button to 10', 'when is the merge'])('no such event, so it goes on to where it belongs: %s', async (t) => {
    expect(await say(fakeCalendar([{ title: 'Gym', start: at(22, 17) }]), t)).toBe(null)
  })
  it('but a real event is found without "my"', async () => {
    const cal = fakeCalendar([{ title: 'Coffee with Aaron', start: at(23, 9) }])
    expect(await say(cal, 'move coffee to thursday')).toMatch(/now Thursday at 9 AM/)
  })
})

describe('undo', () => {
  it('takes off what it just added, even after a restart', async () => {
    const cal = fakeCalendar()
    await say(cal, 'put gym on my calendar tomorrow at 5')
    expect(await say(cal, 'Undo that.')).toMatch(/Gym is off your calendar/)
    expect(cal.all).toEqual([])
  })
  it('puts a moved one back, once', async () => {
    const cal = fakeCalendar([{ title: 'Run', start: at(22, 10) }])
    await say(cal, 'move my run to six')
    expect(await say(cal, 'undo')).toMatch(/back to tomorrow at 10 AM/)
    expect(cal.all[0].start).toBe(at(22, 10))
    expect(await say(cal, 'undo')).toBe(null)
  })
  it('with nothing to undo, or an hour later, "undo" is someone else\'s', async () => {
    const cal = fakeCalendar()
    expect(await say(cal, 'undo that')).toBe(null)
    await say(cal, 'put gym on my calendar tomorrow at 5')
    clock += 61 * 60_000
    expect(await say(cal, 'undo that')).toBe(null)
    expect(cal.all).toHaveLength(1)
  })
  it('an event changed by hand since is left alone', async () => {
    const cal = fakeCalendar()
    await say(cal, 'put gym on my calendar tomorrow at 5')
    cal.all[0].start += HOUR
    expect(await say(cal, 'undo')).toMatch(/changed since/)
    expect(cal.all).toHaveLength(1)
  })
  it('a broken undo file is nothing to undo', async () => {
    for (const bad of ['', '{', '[]', 'null', '{"at":1}']) {
      writeFileSync(undoPath, bad)
      expect(await say(fakeCalendar(), 'undo')).toBe(null)
    }
  })
})

describe('reading', () => {
  it('today means what is left of it', async () => {
    const cal = fakeCalendar([{ title: 'Breakfast', start: at(21, 8) }, { title: 'Gym', start: at(21, 17) }, { title: 'Dinner', start: at(21, 19, 30) }])
    expect(await say(cal, 'What\'s on my calendar?')).toBe('Today: Gym at 5 PM and Dinner at 7:30 PM.')
  })
  it('a day, a clear day, an all-day event, and the same event on two calendars', async () => {
    const cal = fakeCalendar([{ title: 'Holiday', start: at(25, 0), end: at(26, 0), allDay: true }, { title: 'Holiday', start: at(25, 0), end: at(26, 0), allDay: true }])
    expect(await say(cal, 'what do I have on Friday')).toBe('Friday: Holiday, all day.')
    expect(await say(cal, 'whats on my calendar tomorrow')).toBe('Nothing on your calendar tomorrow.')
  })
  it('the week, soonest first', async () => {
    const cal = fakeCalendar([{ title: 'Gym', start: at(22, 17) }, { title: 'Dinner', start: at(26, 18) }, { title: 'Later', start: at(30, 9) }])
    expect(await say(cal, 'what\'s on my calendar this week?')).toBe('In the next seven days: Gym tomorrow at 5 PM and Dinner Saturday at 6 PM.')
  })
  it('when is one thing', async () => {
    const cal = fakeCalendar([{ title: 'Dentist', start: new Date(2027, 0, 1, 9).getTime() / 1000 }])
    expect(await say(cal, 'when is my dentist appointment')).toBe('Dentist is Friday, January 1st at 9 AM.')
  })
})

describe('when it cannot', () => {
  it.each([['no-access', /permission/], ['not-built', /permission/], ['failed', /couldn't reach/], ['read-only', /can't change/]])('%s', async (code, words) => {
    const cal = fakeCalendar(); cal.call.fail = code
    expect(await say(cal, 'put gym on my calendar tomorrow at 5')).toMatch(words)
  })
  it('a change that timed out is never called done, or not done', async () => {
    const cal = fakeCalendar()
    const slow = async (r) => (r.op === 'list' ? cal.call(r) : { ok: false, code: 'timeout' })
    const s = createCalendarSkill({ calendar: slow, now: () => clock, undoPath })
    expect((await s.answer('put gym on my calendar tomorrow at 5')).speech).toMatch(/not sure/)
  })
  it('a calendar that throws is couldn\'t reach', async () => {
    const s = createCalendarSkill({ calendar: async () => { throw new Error('boom') }, now: () => clock, undoPath })
    expect((await s.answer('put gym on my calendar tomorrow at 5')).speech).toMatch(/couldn't reach/)
  })
})

describe('takes: ours or not, without touching the calendar', () => {
  it.each(['put gym on my calendar tomorrow at 5', 'whats on my calendar', 'move my run to six', 'put gym on my calendar'])('ours: %s', (t) => {
    const cal = fakeCalendar()
    expect(skill(cal).takes(t)).toBe(true)
    expect(cal.asked).toEqual([])
  })
  it.each(['', 'undo', 'why would the chat need to open calendar', 'build the calendar page', 'add tests for the calendar parser', 'schedule the merge once the tests pass',
    'push the release to friday', 'change the font size to twelve', 'shift the button to 10', 'change my font size to 12', 'move the merge to tomorrow',
    'the button on my calendar page is broken', 'what do I have to approve', 'when is my pull request going to merge', 'put the calendar thing on hold',
    'schedule gym '.repeat(500)])('not ours: %s', (t) => expect(skill(fakeCalendar()).takes(t)).toBe(false))
})

describe('beside the other instant answers', () => {
  const both = (cal) => createInstantSkills({ now: () => clock, weather: async () => null, timers: { running: () => [], pending: () => [] }, calendar: skill(cal) })
  it('takes and answers a calendar request, and leaves the clock and the timers alone', async () => {
    const cal = fakeCalendar()
    const instant = both(cal)
    expect(instant.takes({ text: 'put gym on my calendar tomorrow at 5' })).toBe(true)
    expect(await instant.answer({ text: 'put gym on my calendar tomorrow at 5', device: 'dot' })).toMatchObject({ skill: 'calendar' })
    expect((await instant.answer({ text: 'what time is it', device: 'dot' })).skill).toBe('time')
    expect((await instant.answer({ text: 'cancel my timer', device: 'dot', canRing: true })).skill).toBe('timer')
    expect(cal.changes()).toHaveLength(1)
  })
  it('a pause never cuts a calendar request short: "for half an hour" may be coming', () => {
    expect(both(fakeCalendar()).complete({ text: 'put gym on my calendar tomorrow at 5' })).toBe(false)
  })
})
