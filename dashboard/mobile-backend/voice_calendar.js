// The owner's calendar by voice (marvin#1842): add something, move something, undo that, and what's on it. Like the
// timers and the weather, a sentence must match from end to end or it isn't ours, and no model guesses a date. Changes
// go ahead without a tap (the owner's decision, 2026-12-21) because each one is said back with its day and time and
// "undo" takes it back. Never by voice: an event with other people on it (they'd be told), or removing one MARVIN didn't
// just add. The app that does the work keeps those two rules itself (config/calendar-app/main.swift).
import { execFile } from 'child_process'
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'fs'
import { homedir } from 'os'
import path from 'path'
import { DURATION, normalise, parseDuration } from './voice_instant.js'

export const DEFAULT_UNDO_PATH = path.join(homedir(), '.claude', 'logs', 'voice-calendar-undo.json')
const UNDO_MS = 60 * 60 * 1000
const MAX_WORDS = 40
const HORIZON_DAYS = 14 // which "run" is meant when you say "move my run"
const LOOKUP_DAYS = 60

const agents = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..', '..')

export function callCalendarApp(request) {
  return new Promise((resolve) => {
    const child = execFile(path.join(homedir(), '.agents', 'venv', 'bin', 'python'), [path.join(agents, 'lib', 'calendar_app.py'), 'call'],
      { timeout: 12_000 }, (err, stdout) => {
        try { resolve(JSON.parse(stdout)) } catch { resolve({ ok: false, code: err?.killed ? 'timeout' : 'failed' }) }
      })
    child.stdin.on('error', () => {})
    child.stdin.end(JSON.stringify(request))
  })
}

// ── days and times ──────────────────────────────────────────────────────────────────────────────────────────────

const HOURS = ['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve']
const MINUTES = { 'oh five': 5, five: 5, ten: 10, fifteen: 15, twenty: 20, 'twenty five': 25, thirty: 30, 'thirty five': 35, forty: 40, 'forty five': 45, fifty: 50, 'fifty five': 55 }
const WEEKDAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday']
const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december']
const NTH = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth', 'eleventh', 'twelfth', 'thirteenth',
  'fourteenth', 'fifteenth', 'sixteenth', 'seventeenth', 'eighteenth', 'nineteenth', 'twentieth', ...['first', 'second', 'third', 'fourth', 'fifth', 'sixth',
    'seventh', 'eighth', 'ninth'].map((x) => `twenty ${x}`), 'thirtieth', 'thirty first']
const longest = (words) => [...words].sort((a, b) => b.length - a.length).join('|')
const H = `(?:1\\d|2[0-3]|\\d|${longest(HOURS)})`
const TIME = new RegExp(`(?:^| )(?:(?<pre>at|from|around) )?(?:(?<word>noon|midnight)|(?<part>half past|quarter past|quarter to) (?<h2>${H})|(?<h>${H})(?: (?<m>[0-5]\\d|${longest(Object.keys(MINUTES))}))?(?<clock> ?oclock)?)(?: ?(?<ap>am|pm|a m|p m))?(?: (?<when>in the morning|in the afternoon|in the evening|at night))?$`)
const DAY = new RegExp(`(?:^| )(?:(?:on|for|this) )?(?:(?<near>today|tonight|tomorrow(?: (?:morning|afternoon|evening|night))?|this (?:morning|afternoon|evening))|(?<next>next )?(?<week>${WEEKDAYS.join('|')})(?: (?<wpart>morning|afternoon|evening|night))?|(?<month>${MONTHS.join('|')}) (?:the )?(?<date>\\d{1,2}(?:st|nd|rd|th)?|${longest(NTH)})|the (?<only>\\d{1,2}(?:st|nd|rd|th)|${longest(NTH)}))$`)
// "from 5 to 6:30": the end is the first such time after the start.
const SPAN = new RegExp(`(?:^| )from (?<from>${H}(?: (?:[0-5]\\d|${longest(Object.keys(MINUTES))}))?(?: ?(?:am|pm|a m|p m))?) (?:to|until|till) (?<to>${H}(?: (?:[0-5]\\d|${longest(Object.keys(MINUTES))}))?(?: ?(?:am|pm|a m|p m))?)$`)
// Words that would mean a day or a time was said but not understood, if they're left in a title.
const LEFTOVER = new RegExp(`\\b(?:today|tonight|tomorrow|${WEEKDAYS.join('|')}|(?:this|next) (?:week|weekend|month|year)|the (?:${longest(NTH)}|\\d{1,2}(?:st|nd|rd|th))|(?:at|from) \\d{1,2})\\b`)
const LONG = new RegExp(`(?:^| )for (?<dur>${DURATION})$`)

function readTime(g) {
  if (g.word) return { h: g.word === 'noon' ? 12 : 0, m: 0, sure: true }
  const spoken = g.h ?? g.h2
  let h = /^\d+$/.test(spoken) ? Number(spoken) : HOURS.indexOf(spoken) + 1
  let m = g.m === undefined ? 0 : /^\d+$/.test(g.m) ? Number(g.m) : MINUTES[g.m]
  const half = (g.ap || '').replace(' ', '') || (g.when ? (/morning/.test(g.when) ? 'am' : 'pm') : '')
  if (half && (h < 1 || h > 12)) return null
  const sure = !!half || h > 12 || h === 0
  if (half) h = (h % 12) + (half === 'pm' ? 12 : 0)
  if (g.part) {
    if (g.part === 'half past') m = 30
    if (g.part === 'quarter past') m = 15
    if (g.part === 'quarter to') return { h, m: -15, sure }
  }
  return { h, m, sure }
}

// Takes the day, the time and the length off the end of a sentence, in any order. { rest, day?, time?, seconds? }
function peel(text) {
  const out = { rest: text }
  for (;;) {
    const long = out.seconds ? null : LONG.exec(out.rest)
    if (long) { out.seconds = parseDuration(long.groups.dur); out.rest = out.rest.slice(0, long.index); continue }
    const span = out.time || out.seconds ? null : SPAN.exec(out.rest)
    if (span) {
      const [a, b] = [span.groups.from, span.groups.to].map((x) => readTime(TIME.exec(`at ${x}`).groups))
      if (a && b) {
        const mins = (t) => t.h * 60 + t.m
        if (!a.sure && b.sure) Object.assign(a, { h: (a.h % 12) + (b.h >= 12 && (a.h % 12) * 60 + a.m < mins(b) - 720 ? 12 : 0), sure: true })
        const day = a.sure && b.sure ? 1440 : 720
        out.time = a
        out.seconds = (((mins(b) - mins(a)) % day + day) % day || day) * 60
        out.rest = out.rest.slice(0, span.index)
        continue
      }
    }
    const time = out.time ? null : TIME.exec(out.rest)
    // A bare number is a time only when something says so: "add chapter 5 to my calendar" has none.
    if (time && (time.groups.pre || time.groups.ap || time.groups.when || time.groups.word || time.groups.part || time.groups.m || time.groups.clock)) {
      const read = readTime(time.groups)
      if (read) { out.time = read; out.rest = out.rest.slice(0, time.index); continue }
    }
    const day = out.day ? null : DAY.exec(out.rest)
    if (day) { out.day = day.groups; out.rest = out.rest.slice(0, day.index); continue }
    out.rest = out.rest.trim()
    return out
  }
}

const midnight = (ms, plus = 0) => { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth(), d.getDate() + plus) }

// The day meant, as local midnight; { ask } when it could be two days; { ask } when there is no such day.
function dayOf(g, now) {
  if (g.near) return { date: midnight(now, g.near.startsWith('tomorrow') ? 1 : 0), named: true }
  if (g.week) {
    const ahead = (WEEKDAYS.indexOf(g.week) - new Date(now).getDay() + 7) % 7 || 7
    const name = g.week.charAt(0).toUpperCase() + g.week.slice(1)
    if (g.next) return { ask: `Do you mean this ${name}, the ${ordinal(midnight(now, ahead).getDate())}, or the one after? Say it with the date.` }
    const today = new Date(now).getDay() === WEEKDAYS.indexOf(g.week)
    return { date: midnight(now, today ? 0 : ahead), week: today }
  }
  const from = midnight(now)
  const said = g.date ?? g.only
  const d = NTH.indexOf(said) + 1 || parseInt(said, 10)
  const month = g.month ? MONTHS.indexOf(g.month) : from.getMonth() + (d < from.getDate() ? 1 : 0)
  let date = new Date(from.getFullYear(), month, d)
  if (date < from) date = new Date(from.getFullYear() + 1, month, d)
  return date.getDate() === d ? { date } : { ask: 'There\'s no such date, so I didn\'t change anything. Which day did you mean?' }
}

// When something starts, in ms. `base`: the day to use when none was said (the event's own, when moving one).
function startOf({ day, time }, now, base = null) {
  const asked = day ? dayOf(day, now) : { date: base ? midnight(base) : midnight(now) }
  if (asked.ask) return asked
  const part = day ? `${day.near || ''} ${day.wpart || ''}` : ''
  const on = (h) => { const d = asked.date; return new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, time.m).getTime() }
  let h = time.h
  if (!time.sure) {
    if (/tonight|evening|night|afternoon/.test(part)) h = h === 12 && !/afternoon/.test(part) ? 24 : (h % 12) + 12
    else if (/morning/.test(part)) h %= 12
    else if (h <= 7) h += 12
    // "Laundry today at nine", said at two in the afternoon, is tonight.
    else if (h < 12 && on(h) <= now && on(h + 12) > now) h += 12
  }
  let at = on(h)
  if (at <= now && !day && !base) at = new Date(at).setDate(new Date(at).getDate() + 1)
  if (at <= now && asked.week) at = new Date(at).setDate(new Date(at).getDate() + 7)
  return at <= now ? { ask: 'That time has already passed, so I didn\'t change anything.' } : { at }
}

// ── saying it ───────────────────────────────────────────────────────────────────────────────────────────────────

const ordinal = (n) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th'}`
const clock = (ms) => new Date(ms).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }).replace(':00', '').replace(/\s/g, ' ')

function sayDay(ms, now) {
  const days = Math.round((midnight(ms) - midnight(now)) / 86_400_000)
  if (days === 0) return 'today'
  if (days === 1) return 'tomorrow'
  const d = new Date(ms)
  const week = d.toLocaleDateString('en-US', { weekday: 'long' })
  return days > 1 && days < 7 ? week : `${week}, ${d.toLocaleDateString('en-US', { month: 'long' })} ${ordinal(d.getDate())}`
}
const sayWhen = (ms, now) => `${sayDay(ms, now)} at ${clock(ms)}`
const list = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}` : xs[0])

function trouble(code) {
  if (code === 'no-access' || code === 'not-built') return 'I don\'t have permission to use your calendar yet. That needs one click on the Mac.'
  if (code === 'has-people') return 'That one has other people on it, and changing it would tell them, so I left it alone.'
  if (code === 'read-only' || code === 'no-calendar') return 'I can\'t change that calendar, so I left it alone.'
  if (code === 'timeout') return 'Your calendar was too slow to answer, so I\'m not sure that worked. Have a look before you count on it.'
  if (code === 'not-found') return 'That event has changed since, so I left it alone.'
  return 'I couldn\'t reach your calendar, so nothing changed.'
}

// ── what was asked ──────────────────────────────────────────────────────────────────────────────────────────────

const MINE = '(?:on|to|in|onto|into) (?:my |the )calendar'
const ADD_FIRST = new RegExp(`^(?:put|add|schedule|create|book) ${MINE} (?<what>.+)$`)
const ADD = new RegExp(`^(?:put|add|schedule|create|book) (?<what>.+?) ${MINE}(?<tail> .+)?$`)
const SCHEDULE = /^(?:schedule|book) (?<what>.+)$/
const MOVE = /^(?:move|reschedule|push|shift|change) (?<rest>.+)$/
const UNDO = /^(?:undo|undo (?:that|it|the last one)|take that back|put it back)$/
const READ = /^(?:whats|what is|what do i have|do i have anything|what have i got|read me|check)(?<mine> (?:(?:happening |coming up )?on )?my (?:calendar|schedule))?(?<tail> .+)?$/
const WHEN_IS = /^(?:when is|whens|what time is) (?:(?:my|the) )?(?<what>[a-z0-9 ]{2,40})$/
const ARTICLE = /^(?:an?|the|my|some) /
const LOOSE = new Set(['a', 'an', 'the', 'my', 'appointment', 'event', 'session', 'with', 'for'])

const words = (s) => normalise(String(s || '').replace(/[^\p{L}\p{N}'’ ]+/gu, ' ')).split(' ').filter(Boolean)
const cleanTitle = (s) => s.trim().replace(ARTICLE, '').replace(/ (?:for|on|at|to)$/, '').trim()
const unclear = (title) => LEFTOVER.test(title)

function understand(text) {
  const t = normalise(text)
  if (!t || t.split(' ').length > MAX_WORDS) return null
  if (UNDO.test(t)) return { kind: 'undo' }

  const add = ADD_FIRST.exec(t) || ADD.exec(t)
  if (add) {
    const got = peel(`${add.groups.what}${add.groups.tail || ''}`)
    const title = cleanTitle(got.rest)
    return title && title.split(' ').length <= 8 ? { kind: 'add', title, ...got } : null
  }
  const schedule = SCHEDULE.exec(t)
  if (schedule) {
    const got = peel(schedule.groups.what)
    const title = cleanTitle(got.rest)
    return got.time && title && title.split(' ').length <= 8 ? { kind: 'add', title, ...got } : null
  }
  const move = MOVE.exec(t)
  if (move) {
    // The first "to" with a day or a time after it: "to quarter to six" has two.
    for (const to of move.groups.rest.matchAll(/ (?:to|until|till) /g)) {
      const after = move.groups.rest.slice(to.index + to[0].length)
      const when = [peel(after), peel(`at ${after}`)].find((p) => !p.rest && !p.seconds && (p.day || p.time))
      if (!when) continue
      const what = move.groups.rest.slice(0, to.index).replace(new RegExp(` ${MINE}$`), '')
      const from = peel(what)
      // "my 5 pm workout": the time can come first.
      const first = from.time ? null : new RegExp(`^(?:(?:my|the) )?(?<at>${H}(?: [0-5]\\d)? ?(?:am|pm|a m|p m)) (?<name>.+)$`).exec(from.rest)
      if (first) Object.assign(from, { time: readTime(TIME.exec(first.groups.at).groups), rest: first.groups.name })
      const title = cleanTitle(from.rest)
      // "Move my run" is about the owner's day. "Push the release to Friday" is work, unless there is such an event.
      const mine = /^my /.test(what) && !/^change /.test(t) || new RegExp(MINE).test(move.groups.rest)
      return title && !/^(?:it|that|this|them)$/.test(title) && title.split(' ').length <= 6 ? { kind: 'move', title, from, to: when, mine } : null
    }
    return null
  }
  const read = READ.exec(t)
  if (read && read.groups.mine && /^ (?:this|for the) week$/.test(read.groups.tail || '')) return { kind: 'week' }
  if (read && (read.groups.mine || /^(?:what do i have|do i have anything|what have i got)/.test(t))) {
    const got = peel((read.groups.tail || '').replace(/^ (?:going on|planned|scheduled|happening)\b/, ''))
    if (got.rest || got.time || got.seconds || (!read.groups.mine && !got.day)) return null
    return { kind: 'read', day: got.day }
  }
  const when = WHEN_IS.exec(t)
  if (when) return { kind: 'when', title: when.groups.what }
  return null
}

// The title as it was said: normalising dropped the capitals ("dinner with Noah").
function asSaid(title, text) {
  const found = new RegExp(title.split(' ').map((w) => w.split('').map((c) => c.replace(/[^a-z0-9]/g, '\\$&')).join('[\'’]?')).join('[^a-z0-9]+'), 'i').exec(text)
  const s = found ? found[0] : title
  return s.charAt(0).toUpperCase() + s.slice(1)
}

export function createCalendarSkill({ calendar = callCalendarApp, now = Date.now, undoPath = DEFAULT_UNDO_PATH } = {}) {
  const ask = async (request) => {
    try { return (await calendar(request)) || { ok: false, code: 'failed' } } catch (err) {
      console.error(`voice: calendar failed: ${err.message}`)
      return { ok: false, code: 'failed' }
    }
  }
  const events = (from, to) => ask({ op: 'list', from: from / 1000, to: to / 1000 })
  const lastChange = () => {
    try {
      const last = JSON.parse(readFileSync(undoPath, 'utf-8'))
      return last?.event?.id && Number.isFinite(last.at) && now() - last.at < UNDO_MS ? last : null
    } catch { return null }
  }
  const remember = (change) => {
    try {
      mkdirSync(path.dirname(undoPath), { recursive: true })
      writeFileSync(`${undoPath}.tmp`, JSON.stringify({ at: now(), ...change }), { mode: 0o600 })
      renameSync(`${undoPath}.tmp`, undoPath)
      return true
    } catch (err) {
      console.error(`voice: calendar undo not saved: ${err.message}`)
      return false
    }
  }
  const undoHint = (saved) => (saved ? ' Say undo if that\'s wrong.' : '')

  async function add(asked, text) {
    if (unclear(asked.title)) return 'I didn\'t catch the day and time, so I didn\'t add anything. Say it like this: put gym on my calendar tomorrow at 5.'
    const title = asSaid(asked.title, text)
    if (!asked.time) return `What time should ${title} be? Say it again with a time.`
    const start = startOf(asked, now())
    if (start.ask) return start.ask
    const end = start.at + (asked.seconds || 3600) * 1000
    const there = await events(start.at, end)
    if (!there.ok) return trouble(there.code)
    const busy = there.events.filter((e) => !e.allDay)
    if (busy.some((e) => e.start * 1000 === start.at && e.title.toLowerCase() === title.toLowerCase())) return `${title} is already on your calendar for ${sayWhen(start.at, now())}.`
    const done = await ask({ op: 'add', title, start: start.at / 1000, end: end / 1000 })
    if (!done.ok) return trouble(done.code)
    const saved = remember({ op: 'add', event: done.event })
    const clash = [...new Set(busy.map((e) => e.title))]
    return `${title} is on your calendar for ${sayWhen(start.at, now())}.${clash.length ? ` It overlaps ${list(clash)}.` : ''}${undoHint(saved)}`
  }

  const fits = (title, e) => {
    const has = new Set(words(e.title))
    const want = words(title).filter((w) => !LOOSE.has(w))
    return want.length > 0 && want.every((w) => has.has(w))
  }

  async function move(asked) {
    let from = now()
    let to = midnight(now(), HORIZON_DAYS).getTime()
    if (asked.from.day) {
      const day = dayOf(asked.from.day, now())
      if (day.ask) return day.ask
      from = Math.max(now(), day.date.getTime())
      to = midnight(day.date, 1).getTime()
    }
    const all = await events(from, to)
    if (!all.ok) return trouble(all.code)
    const atTime = (e) => {
      const { time } = asked.from
      if (!time) return true
      const d = new Date(e.start * 1000)
      const mins = d.getHours() * 60 + d.getMinutes()
      return time.sure ? mins === time.h * 60 + time.m : mins % 720 === (time.h * 60 + time.m) % 720
    }
    const found = all.events.filter((e) => !e.allDay && e.start * 1000 > now() && fits(asked.title, e) && atTime(e))
    if (!found.length) return !asked.mine ? null : `I can't find ${asked.title} on your calendar${asked.from.day ? ' that day' : ' in the next two weeks'}.`
    const one = found[0]
    const same = found.filter((e) => midnight(e.start * 1000).getTime() === midnight(one.start * 1000).getTime())
    if (same.length > 1) return `Which one? ${list(same.map((e) => `${e.title} at ${clock(e.start * 1000)}`))}. Say it with its time, like: move my ${clock(same[0].start * 1000)} ${asked.title}.`
    if (one.people) return trouble('has-people')
    if (!one.writable) return trouble('read-only')
    const was = new Date(one.start * 1000)
    const start = startOf({ day: asked.to.day, time: asked.to.time || { h: was.getHours(), m: was.getMinutes(), sure: true } }, now(), one.start * 1000)
    if (start.ask) return start.ask
    if (start.at === one.start * 1000) return `${one.title} is already ${sayWhen(start.at, now())}.`
    const done = await ask({ op: 'move', id: one.id, start: one.start, newStart: start.at / 1000, newEnd: start.at / 1000 + (one.end - one.start) })
    if (!done.ok) return trouble(done.code)
    const saved = remember({ op: 'move', event: done.event, from: { start: one.start, end: one.end } })
    return `${one.title} is now ${sayWhen(start.at, now())}.${undoHint(saved)}`
  }

  async function undo() {
    const last = lastChange()
    if (!last) return null
    const { event } = last
    const back = last.op === 'move' && last.from
    const done = await ask(back
      ? { op: 'move', id: event.id, start: event.start, newStart: last.from.start, newEnd: last.from.end }
      : { op: 'remove', id: event.id, start: event.start, title: event.title })
    if (!done.ok) return trouble(done.code)
    rmSync(undoPath, { force: true })
    return back ? `${event.title} is back to ${sayWhen(last.from.start * 1000, now())}.` : `${event.title} is off your calendar.`
  }

  async function read(asked) {
    const day = asked.day ? dayOf(asked.day, now()) : { date: midnight(now()) }
    if (day.ask) return day.ask
    const got = await events(Math.max(now(), day.date.getTime()), midnight(day.date, 1).getTime())
    if (!got.ok) return trouble(got.code)
    const name = sayDay(day.date.getTime(), now())
    const said = [...new Set(got.events.map((e) => (e.allDay ? `${e.title}, all day` : `${e.title} at ${clock(e.start * 1000)}`)))]
    if (!said.length) return `Nothing ${name === 'today' ? 'else ' : ''}on your calendar ${/^(?:today|tomorrow)$/.test(name) ? name : `on ${name}`}.`
    const more = said.length > 6 ? said.splice(6).length : 0
    return `${name.charAt(0).toUpperCase()}${name.slice(1)}: ${more ? `${said.join(', ')}, and ${more} more` : list(said)}.`
  }

  async function week() {
    const got = await events(now(), midnight(now(), 7).getTime())
    if (!got.ok) return trouble(got.code)
    const said = [...new Set(got.events.map((e) => (e.allDay ? `${e.title} ${sayDay(Math.max(now(), e.start * 1000), now())}` : `${e.title} ${sayWhen(e.start * 1000, now())}`)))]
    if (!said.length) return 'Nothing on your calendar in the next seven days.'
    const more = said.length > 6 ? said.splice(6).length : 0
    return `In the next seven days: ${more ? `${said.join(', ')}, and ${more} more` : list(said)}.`
  }

  async function when(asked) {
    const got = await events(now(), midnight(now(), LOOKUP_DAYS).getTime())
    if (!got.ok) return trouble(got.code)
    const e = got.events.find((x) => fits(asked.title, x))
    return e ? `${e.title} is ${e.allDay ? sayDay(e.start * 1000, now()) : sayWhen(e.start * 1000, now())}.` : null
  }

  return {
    // Ours for certain, without touching the calendar. "Undo" and "when is my ..." could be about a chat's work.
    takes(text) {
      const asked = understand(text)
      return ['add', 'read', 'week'].includes(asked?.kind) || (asked?.kind === 'move' && asked.mine)
    },
    async answer(text) {
      const asked = understand(text)
      if (!asked) return null
      const speech = await { add, move, undo, read, week, when }[asked.kind](asked, text)
      return speech ? { skill: 'calendar', speech } : null
    }
  }
}
