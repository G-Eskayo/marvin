// Instant answers (marvin#1816, tier 1 of the voice plan): time, date, weather, timers, the calendar
// (voice_calendar.js, handed in) and how the projects are going (voice_projects.js, handed in, marvin#1869), answered from the clock, the forecast, the timer store and the calendar, before any model is asked. A question must match a pattern from end to end; anything
// with something left over returns null and takes the normal route, so this never answers half a question.
import { createWeather, speakWeather } from './voice_weather.js'
import { createTimerStore, MAX_SECONDS } from './voice_timers.js'

const LEAD = /^(?:(?:hey|hi|ok|okay|so|and|um|uh|marvin|jarvis|please|actually|(?:can|could|would|will) you(?: please)?(?: tell me| check)?|do you know|tell me|i want to know|just)\s+)+/
const TAIL = /\s+(?:please|marvin|jarvis|thanks|thank you)$/

export function normalise(text) {
  let t = String(text || '').toLowerCase().replace(/[’']/g, '').replace(/[-,.?!;:]+/g, ' ').replace(/\s+/g, ' ').trim()
  t = t.replace(LEAD, '')
  while (TAIL.test(t)) t = t.replace(TAIL, '')
  return t
}

// ── time and date ───────────────────────────────────────────────────────────────────────────────────────────────

const TIME = /^(?:whats the time|what is the time|what time is it|what time it is|what the time is|the time|time|(?:do )?you have the time|got the time)(?: right now| now)?$/
const DATE = /^(?:(?:whats|what is) (?:the date|todays date|the date today|today|the day)|what (?:day|date) (?:is it|is today|it is)|what day of the week is it|todays date|the date)(?: today| right now)?$/

// ── durations ───────────────────────────────────────────────────────────────────────────────────────────────────

const ONES = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve',
  'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen']
const TENS = { twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90 }
const ONE = ONES.slice(1, 10).join('|')
const NUM = `(?:\\d+|(?:${Object.keys(TENS).join('|')})(?: (?:${ONE}))?|${ONES.slice(1).reverse().join('|')}|an?)`
const UNIT = '(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)'
const PIECE = `(?:half an hour|half a minute|(?:a )?quarter of an hour|${NUM} and a half ${UNIT}|${NUM} ${UNIT}(?: and a half)?)`
export const DURATION = `${PIECE}(?: (?:and )?${PIECE})*`

function number(s) {
  if (/^\d+$/.test(s)) return Number(s)
  if (s === 'a' || s === 'an') return 1
  return s.split(' ').reduce((n, w) => n + (TENS[w] ?? ONES.indexOf(w)), 0)
}

export function parseDuration(s) {
  if (!new RegExp(`^${DURATION}$`).test(s)) return null
  let total = 0
  for (const [piece] of s.matchAll(new RegExp(PIECE, 'g'))) {
    if (piece === 'half an hour') { total += 1800; continue }
    if (piece === 'half a minute') { total += 30; continue }
    if (piece.endsWith('quarter of an hour')) { total += 900; continue }
    const unit = /\bh(?:ou)?rs?\b/.test(piece) ? 3600 : /\bmin/.test(piece) ? 60 : 1
    total += (number(new RegExp(`^${NUM}`).exec(piece)[0]) + (piece.includes('and a half') ? 0.5 : 0)) * unit
  }
  return Math.round(total)
}

export function sayDuration(seconds) {
  const parts = [[Math.floor(seconds / 3600), 'hour'], [Math.floor(seconds / 60) % 60, 'minute'], [seconds % 60, 'second']]
    .filter(([n]) => n).map(([n, u]) => `${n} ${u}${n === 1 ? '' : 's'}`)
  return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0] || 'no time'
}

// ── timers ──────────────────────────────────────────────────────────────────────────────────────────────────────

const MAKE = '(?:(?:set|start|make|create|give me|add|put on)(?: me)? )?'
const SET_FOR = new RegExp(`^${MAKE}(?:an? |the |another )?(?:(?<label>[a-z]+(?: [a-z]+)?) )?timer (?:for |of )?(?<dur>${DURATION})(?: (?:called|named|for)(?: the)? (?<name>[a-z ]{1,30}))?$`)
const SET_LONG = new RegExp(`^${MAKE}(?:an? |another )?(?<dur>${DURATION}) (?:(?<label>[a-z]+(?: [a-z]+)?) )?timer(?: (?:called|named|for)(?: the)? (?<name>[a-z ]{1,30}))?$`)
const SET_BARE = /^(?:set|start|make|create)(?: me)?(?: an?| another)? timer$/
const LEFT = /^(?:how (?:much time|long|much longer|much) (?:is |do i have )?(?:left|remaining)?(?: is left)?(?: (?:on|for|in) (?:the|my) (?:(?<name>[a-z ]+?) )?timers?)?|(?:whats|what is) left on (?:the|my) (?:(?<name2>[a-z ]+?) )?timers?|(?:check|how are) (?:the|my) timers?)$/
const CANCEL = /^(?:cancel|stop|clear|delete|remove|end|turn off|kill) (?:(?<all>all)(?: (?:of )?(?:the|my))? timers|(?:the |my )?(?:(?<name>[a-z ]+?) )?timers?)$/

const timerName = (t) => (t.name ? `${t.name} timer` : `${sayDuration(t.seconds).replace(/s\b/g, '')} timer`)

function timerSkill(t, { device, timers, now }) {
  const reply = (speech) => ({ skill: 'timer', speech, timers: timers.pending(device) })
  const set = SET_FOR.exec(t) || SET_LONG.exec(t)
  if (set) {
    const seconds = parseDuration(set.groups.dur)
    if (!seconds || seconds > MAX_SECONDS) return reply('I can set a timer for up to 24 hours.')
    const name = (set.groups.name || set.groups.label || '').trim() || null
    timers.create({ device, seconds, name })
    return reply(`${name ? `${name.charAt(0).toUpperCase()}${name.slice(1)} timer` : 'Timer'} set for ${sayDuration(seconds)}.`)
  }
  if (SET_BARE.test(t)) return reply('For how long? Say it like this: set a timer for 5 minutes.')

  const left = LEFT.exec(t)
  const cancel = left ? null : CANCEL.exec(t)
  if (!left && !cancel) return null
  const running = timers.running(device)
  // "How long is left" with no timer running, and no mention of one, is about something else.
  if (!running.length) return /timer/.test(t) ? reply("You don't have any timers running.") : null
  const wanted = (left || cancel).groups.name || left?.groups.name2
  const chosen = wanted ? running.filter((x) => x.name === wanted || sayDuration(x.seconds) === wanted || parseDuration(wanted) === x.seconds) : running
  if (!chosen.length) return reply(`I don't have a ${wanted} timer. You have ${running.map((x) => `a ${timerName(x)}`).join(' and ')}.`)

  if (left) {
    const remaining = (x) => sayDuration(Math.max(1, Math.round((x.endsAt - now()) / 1000)))
    if (chosen.length === 1) return reply(`${remaining(chosen[0])} left${running.length > 1 || chosen[0].name ? ` on your ${timerName(chosen[0])}` : ''}.`)
    return reply(`${chosen.map((x) => `${remaining(x)} on your ${timerName(x)}`).join(', and ')}.`)
  }
  if (chosen.length > 1 && !cancel.groups.all && !/timers$/.test(t)) {
    return reply(`Which one? You have ${chosen.map((x) => `a ${timerName(x)}`).join(' and ')}. Or say, cancel all timers.`)
  }
  timers.cancel(device, chosen.map((x) => x.id))
  return reply(chosen.length > 1 ? `Cancelled all ${chosen.length} timers.` : `Cancelled your ${timerName(chosen[0])}.`)
}

// ── weather ─────────────────────────────────────────────────────────────────────────────────────────────────────

const DAY = 'right now|now|currently|today|tonight|tomorrow|(?:on |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)'
const WHEN = new RegExp(`(?:^| )(?:for )?(${DAY})$`)
const WHERE = / (?:in|for|at) (?!the\b)([a-z ]+)$/
const ASK_WEATHER = /^(?:(?:whats|what is|hows|how is|what will|give me|check|how does|what does) )?(?:the )?(?:weather|forecast|weather forecast)(?: (?:be|look|looking|going to be|supposed to be|gonna be))?(?: like)?(?: outside)?$/
const ASK_TEMP = /^(?:(?:whats|what is) the temperature|how (?:hot|cold|warm) is it|is it (?:hot|cold|warm))(?: outside)?$/
const ASK_RAIN = /^(?:(?:will it|is it going to|is it gonna|is it supposed to|does it look like) (?:rain|snow)|is it (?:raining|snowing)|(?:do|will) i need an umbrella|(?:whats|what is) the chance of (?:rain|snow))(?: outside)?$/

export function parseWeather(t) {
  let rest = t
  let day = null
  let place = null
  // The day and the place come in either order: "tomorrow in Aurora", "in Aurora tomorrow".
  for (let i = 0; i < 2; i++) {
    const when = day ? null : WHEN.exec(rest)
    if (when) { day = when[1].replace(/^(?:on|this) /, '').replace(/^(?:right now|currently)$/, 'now'); rest = rest.slice(0, when.index); continue }
    const where = place ? null : WHERE.exec(rest)
    if (where) { place = where[1].trim(); rest = rest.slice(0, where.index) }
  }
  if (place === 'here' || place === 'home') place = null
  if (ASK_WEATHER.test(rest)) return { about: 'weather', day: day || 'today', place }
  if (ASK_TEMP.test(rest)) return { about: 'weather', day: day || 'now', place }
  if (ASK_RAIN.test(rest)) return { about: 'rain', day: day || (/ing\b/.test(rest) && !/going/.test(rest) ? 'now' : 'today'), place }
  return null
}

// ── the skills together ─────────────────────────────────────────────────────────────────────────────────────────

export function createInstantSkills({ now = Date.now, weather = createWeather(), timers = createTimerStore(), calendar = null, projects = null } = {}) {
  return {
    timers,
    // Whether this is a whole question that answer() would take, without answering it: the Dot asks during a pause, to
    // stop listening early. A question people often add to ("what's the weather" ... "in Aurora") is not whole yet.
    complete({ text, canRing = false }) {
      const t = normalise(text)
      if (!t) return false
      if (TIME.test(t) || DATE.test(t) || projects?.takes(text)) return true
      if (canRing && !SET_BARE.test(t) && [SET_FOR, SET_LONG, CANCEL].some((re) => re.test(t)) && /timer/.test(t)) return true
      const asked = parseWeather(t)
      return !!asked && !!(asked.place || WHEN.test(t))
    },
    // Whether answer() would take this, once the speaker has finished: nothing more is coming, so "what's the weather"
    // counts, and so does a timer with no length yet (the answer asks how long).
    takes({ text, canRing = false }) {
      const t = normalise(text)
      if (!t) return false
      return TIME.test(t) || DATE.test(t) || !!parseWeather(t) || !!calendar?.takes(text) || !!projects?.takes(text) || (canRing && /timer/.test(t) && [SET_BARE, SET_FOR, SET_LONG, CANCEL, LEFT].some((re) => re.test(t)))
    },
    // { skill, speech, timers? } or null: not one of ours, or we couldn't find out.
    async answer({ text, device, canRing = false }) {
      const t = normalise(text)
      if (!t) return null
      if (TIME.test(t)) return { skill: 'time', speech: `It's ${new Date(now()).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}.` }
      if (DATE.test(t)) return { skill: 'date', speech: `It's ${new Date(now()).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })}.` }
      if (canRing) {
        const timer = timerSkill(t, { device, timers, now })
        if (timer) return timer
      }
      if (projects?.takes(text)) return projects.answer(text)
      const asked = parseWeather(t)
      if (!asked) return calendar ? calendar.answer(text) : null
      try {
        const report = await weather(asked.place)
        const speech = report && speakWeather(report, { ...asked, nowMs: now() })
        return speech ? { skill: 'weather', speech } : null
      } catch (err) {
        console.error(`voice: weather failed, asking the deep brain: ${err.message}`)
        return null
      }
    }
  }
}
