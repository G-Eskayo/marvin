// Weather for a spoken question, with no model (marvin#1816): weather.gov for the forecast and active warnings,
// Open-Meteo's geocoder to find a named US city. Home is ~/.claude/voice-places.json: {"home": {"name", "lat", "lon"}}.
// Every function that can't answer throws or returns null, and the turn goes to the deep brain instead.
import { existsSync, readFileSync } from 'fs'
import { homedir } from 'os'
import path from 'path'

export const DEFAULT_PLACES_PATH = path.join(homedir(), '.claude', 'voice-places.json')
const FRESH_MS = 5 * 60 * 1000
const HEADERS = { 'User-Agent': 'marvin-voice', Accept: 'application/geo+json, application/json' }

const STATES = ['alabama', 'alaska', 'arizona', 'arkansas', 'california', 'colorado', 'connecticut', 'delaware', 'florida',
  'georgia', 'hawaii', 'idaho', 'illinois', 'indiana', 'iowa', 'kansas', 'kentucky', 'louisiana', 'maine', 'maryland',
  'massachusetts', 'michigan', 'minnesota', 'mississippi', 'missouri', 'montana', 'nebraska', 'nevada', 'new hampshire',
  'new jersey', 'new mexico', 'new york', 'north carolina', 'north dakota', 'ohio', 'oklahoma', 'oregon', 'pennsylvania',
  'rhode island', 'south carolina', 'south dakota', 'tennessee', 'texas', 'utah', 'vermont', 'virginia', 'washington',
  'west virginia', 'wisconsin', 'wyoming']

export function loadHome(file = DEFAULT_PLACES_PATH) {
  if (!existsSync(file)) return null
  try {
    const h = JSON.parse(readFileSync(file, 'utf-8'))?.home
    return h && Number.isFinite(h.lat) && Number.isFinite(h.lon) ? { name: h.name || null, lat: h.lat, lon: h.lon } : null
  } catch (err) {
    console.error(`voice-places: ignoring malformed ${file}: ${err.message}`)
    return null
  }
}

// "aurora colorado" -> { city: 'aurora', state: 'colorado' }. "new york" alone stays a city.
export function splitPlace(place) {
  const p = place.trim().toLowerCase()
  const state = STATES.filter((s) => p.endsWith(` ${s}`)).sort((a, b) => b.length - a.length)[0]
  return state ? { city: p.slice(0, -state.length).trim(), state } : { city: p, state: null }
}

// Many US cities share a name: of the sizeable ones, the nearest to home is the one meant.
export function pickPlace(results, { state, home }) {
  let c = (results || []).filter((r) => r.country_code === 'US' && (!state || (r.admin1 || '').toLowerCase() === state))
  if (!c.length) return null
  const biggest = Math.max(...c.map((r) => r.population || 0))
  c = c.filter((r) => (r.population || 0) >= biggest * 0.2)
  const far = (r) => home
    ? (r.latitude - home.lat) ** 2 + ((r.longitude - home.lon) * Math.cos(home.lat * Math.PI / 180)) ** 2
    : -(r.population || 0)
  const best = c.reduce((a, b) => (far(b) < far(a) ? b : a))
  return { name: `${best.name}, ${best.admin1}`, lat: best.latitude, lon: best.longitude }
}

export function createWeather({ fetchFn = fetch, home, now = Date.now, timeoutMs = 3000 } = {}) {
  const getHome = () => (home === undefined ? loadHome() : home)
  const places = new Map()
  const points = new Map()
  const reports = new Map()

  async function getJson(url, signal) {
    const r = await fetchFn(url, { headers: HEADERS, signal })
    if (!r.ok) throw new Error(`${new URL(url).hostname} HTTP ${r.status}`)
    return r.json()
  }

  async function locate(place, signal) {
    if (!place) return getHome()
    if (!places.has(place)) {
      const { city, state } = splitPlace(place)
      const data = await getJson(`https://geocoding-api.open-meteo.com/v1/search?count=20&name=${encodeURIComponent(city)}`, signal)
      const found = pickPlace(data.results, { state, home: getHome() })
      if (!found) return null
      places.set(place, found)
    }
    return places.get(place)
  }

  // { name, periods, hourly, alerts } or null when there's no such place. `alerts` is null if they couldn't be read:
  // the speaker must say so rather than imply there are none.
  return async function report(place) {
    const signal = AbortSignal.timeout(timeoutMs)
    const at = await locate(place, signal)
    if (!at) return null
    const key = `${at.lat.toFixed(4)},${at.lon.toFixed(4)}`
    const kept = reports.get(key)
    if (kept && now() - kept.at < FRESH_MS) return kept.report
    if (!points.has(key)) points.set(key, (await getJson(`https://api.weather.gov/points/${key}`, signal)).properties)
    const p = points.get(key)
    const [forecast, hourly, alerts] = await Promise.all([
      getJson(p.forecast, signal),
      getJson(p.forecastHourly, signal),
      getJson(`https://api.weather.gov/alerts/active?point=${key}`, signal).then((a) => a.features.map((f) => f.properties), () => null)
    ])
    const report = { name: place ? at.name : null, periods: forecast.properties.periods, hourly: hourly.properties.periods, alerts }
    if (!report.periods?.length || !report.hourly?.length) throw new Error('weather.gov sent an empty forecast')
    if (alerts) reports.set(key, { at: now(), report })
    return report
  }
}

// ── saying it ───────────────────────────────────────────────────────────────────────────────────────────────────

const DAYS = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday']
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1)

function addDays(date, n) {
  const d = new Date(`${date}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + n)
  return d.toISOString().slice(0, 10)
}

const chance = (p) => p?.probabilityOfPrecipitation?.value ?? 0

function wind(p) {
  const top = Math.max(0, ...(String(p.windSpeed).match(/\d+/g) || []).map(Number))
  return top >= 20 ? `, and wind up to ${top} miles an hour` : ''
}

function describe(p, label) {
  const sky = String(p.shortForecast).toLowerCase()
  const wet = chance(p) >= 20 ? ` and a ${chance(p)} percent chance of rain or snow` : ''
  return `${label}, ${sky}, with a ${p.isDaytime ? 'high' : 'low'} of ${p.temperature}${wet}${wind(p)}.`
}

// "10 AM", with the day when it isn't today, in the place's own time (the ISO strings carry its offset).
function clock(iso, today) {
  const [, date, hh, mm] = /^(\d{4}-\d\d-\d\d)T(\d\d):(\d\d)/.exec(iso) || []
  if (!date) return null
  const h = Number(hh)
  const time = `${h % 12 || 12}${mm === '00' ? '' : `:${mm}`} ${h < 12 ? 'AM' : 'PM'}`
  return date === today ? time : `${time} ${date === addDays(today, 1) ? 'tomorrow' : cap(DAYS[new Date(`${date}T12:00:00Z`).getUTCDay()])}`
}

function warnings(alerts, today, nowMs) {
  if (alerts == null) return "I couldn't check for weather warnings."
  const seen = new Set()
  const said = []
  for (const a of alerts) {
    if (!a.event || seen.has(a.event)) continue
    seen.add(a.event)
    const start = a.onset && Date.parse(a.onset) > nowMs ? clock(a.onset, today) : null
    const end = (a.ends || a.expires) ? clock(a.ends || a.expires, today) : null
    const name = a.event.toLowerCase()
    said.push(`${/^[aeiou]/.test(name) ? 'an' : 'a'} ${name}${start ? ` from ${start}` : ''}${end ? `${start ? ' to' : ' until'} ${end}` : ''}`)
  }
  return said.length ? `There's ${said.slice(0, 2).join(' and ')}.` : ''
}

// `day`: 'now', 'today', 'tonight', 'tomorrow' or a weekday. `about`: 'weather' or 'rain'. Null when the forecast
// doesn't cover it.
export function speakWeather(report, { day = 'today', about = 'weather', nowMs = Date.now() } = {}) {
  const { name, periods, hourly, alerts } = report
  const today = hourly[0].startTime.slice(0, 10)
  const where = name ? `In ${name}, ` : ''
  const dayOf = (date) => periods.find((p) => p.isDaytime && p.startTime.startsWith(date))
  const nightOf = (date) => periods.find((p) => !p.isDaytime && p.startTime.startsWith(date) && Number(p.startTime.slice(11, 13)) >= 12)
  const nowLine = `${where ? `${where}it's` : "It's"} ${hourly[0].temperature} degrees and ${String(hourly[0].shortForecast).toLowerCase()} now.`
  const join = (...parts) => parts.filter(Boolean).join(' ')

  let date = today
  if (day === 'tomorrow') date = addDays(today, 1)
  else if (DAYS.includes(day)) {
    const from = new Date(`${today}T12:00:00Z`).getUTCDay()
    date = addDays(today, (DAYS.indexOf(day) - from + 7) % 7)
  }
  const label = day === 'tomorrow' ? 'tomorrow' : date === today ? 'today' : cap(day)
  const daytime = day === 'tonight' || day === 'now' ? null : dayOf(date)
  const night = day === 'tonight' ? nightOf(today) || periods.find((p) => !p.isDaytime) : day === 'now' ? null : nightOf(date)

  if (about === 'rain') {
    if (day === 'now') return `${nowLine} The chance of rain or snow this hour is ${chance(hourly[0])} percent.`
    const parts = [daytime && `${chance(daytime)} percent ${label}`, night && `${chance(night)} percent ${date === today ? 'tonight' : 'that night'}`].filter(Boolean)
    return parts.length ? `${where ? `${where}the` : 'The'} chance of rain or snow is ${parts.join(' and ')}.` : null
  }
  if (day === 'now') return join(nowLine, warnings(alerts, today, nowMs))
  if (!daytime && !night) return null
  if (date === today) {
    return join(nowLine, daytime && describe(daytime, 'Today'), night && describe(night, 'Tonight'), warnings(alerts, today, nowMs))
  }
  return join(daytime && describe(daytime, cap(`${where}${label}`)), night && describe(night, daytime ? 'That night' : cap(`${where}${label} night`)))
}
