import { describe, it, expect } from 'vitest'
import { createWeather, pickPlace, speakWeather, splitPlace } from '../mobile-backend/voice_weather.js'

const p = (start, isDaytime, temperature, shortForecast, pop, windSpeed = '5 mph') =>
  ({ startTime: `${start}-07:00`, isDaytime, temperature, shortForecast, probabilityOfPrecipitation: { value: pop }, windSpeed })
const periods = [
  p('2026-12-21T00:00:00', false, 41, 'Mostly Cloudy', 0), p('2026-12-21T06:00:00', true, 63, 'Mostly Sunny', 4, '14 to 25 mph'),
  p('2026-12-21T18:00:00', false, 28, 'Light Snow Likely', 65), p('2026-12-22T06:00:00', true, 32, 'Light Snow Likely', 65),
  p('2026-12-22T18:00:00', false, 20, 'Clear', null)
]
const hourly = [p('2026-12-21T00:00:00', false, 44, 'Mostly Cloudy', 1)]
const flag = { event: 'Red Flag Warning', onset: '2026-12-21T10:00:00-07:00', ends: '2026-12-21T18:00:00-07:00' }
const nowMs = Date.parse('2026-12-21T00:35:00-07:00')
const rep = (extra) => ({ name: 'Aurora, Colorado', periods, hourly, alerts: [flag], ...extra })

describe('speakWeather', () => {
  it('today, asked after midnight: this day and this evening, not last night', () => {
    expect(speakWeather(rep(), { nowMs })).toBe("In Aurora, Colorado, it's 44 degrees and mostly cloudy now. Today, mostly sunny, with a high of 63, and wind up to 25 miles an hour. Tonight, light snow likely, with a low of 28 and a 65 percent chance of rain or snow. There's a red flag warning from 10 AM to 6 PM.")
  })
  it('says so when warnings could not be read, and nothing when there are none', () => {
    expect(speakWeather(rep({ alerts: null }), { nowMs })).toContain("I couldn't check for weather warnings.")
    expect(speakWeather(rep({ alerts: [] }), { nowMs })).not.toMatch(/warning/)
  })
  it('in the evening there is no daytime left, so only tonight', () => {
    const s = speakWeather(rep({ name: null, periods: periods.slice(2), hourly: [p('2026-12-21T19:00:00', false, 35, 'Cloudy', 9)], alerts: [] }), { nowMs })
    expect(s).toBe("It's 35 degrees and cloudy now. Tonight, light snow likely, with a low of 28 and a 65 percent chance of rain or snow.")
  })
  it('tomorrow and a weekday are the same day here', () => {
    const t = speakWeather(rep({ name: null }), { day: 'tomorrow', nowMs })
    expect(t).toBe('Tomorrow, light snow likely, with a high of 32 and a 65 percent chance of rain or snow. That night, clear, with a low of 20.')
    expect(speakWeather(rep({ name: null }), { day: 'tuesday', nowMs })).toBe(t.replace('Tomorrow', 'Tuesday'))
  })
  it('rain questions get the chance', () => {
    expect(speakWeather(rep({ name: null }), { about: 'rain', nowMs })).toBe('The chance of rain or snow is 4 percent today and 65 percent tonight.')
  })
  it('a day past the forecast is null, for a brain to answer', () => {
    expect(speakWeather(rep(), { day: 'sunday', nowMs })).toBeNull()
    expect(speakWeather(rep(), { day: 'sunday', about: 'rain', nowMs })).toBeNull()
  })
})

const city = (name, admin1, latitude, longitude, population, country_code = 'US') => ({ name, admin1, latitude, longitude, population, country_code })
const auroras = [city('Aurora', 'Illinois', 41.76, -88.32, 200661), city('Aurora', 'Colorado', 39.73, -104.83, 359407), city('Aurora', 'Nebraska', 40.87, -98, 4479), city('Aurora', 'Ontario', 44, -79.5, 55000, 'CA')]
describe('finding the place', () => {
  it('the nearest sizeable one, unless a state is named', () => {
    expect(pickPlace(auroras, { home: { lat: 40, lon: -105 } }).name).toBe('Aurora, Colorado')
    expect(pickPlace(auroras, { home: { lat: 41.9, lon: -87.6 } }).name).toBe('Aurora, Illinois')
    expect(pickPlace(auroras, { state: 'nebraska', home: { lat: 40, lon: -105 } }).name).toBe('Aurora, Nebraska')
    expect(pickPlace([auroras[3]], { home: null })).toBeNull()
  })
  it('reads the state off the end', () => {
    expect(splitPlace('Aurora Colorado')).toEqual({ city: 'aurora', state: 'colorado' })
    expect(splitPlace('new york')).toEqual({ city: 'new york', state: null })
    expect(splitPlace('charleston west virginia')).toEqual({ city: 'charleston', state: 'west virginia' })
  })
})

describe('fetching', () => {
  const ok = (body) => ({ ok: true, json: async () => body })
  function net({ alertsFail = false } = {}) {
    const urls = []
    return { urls, fetchFn: async (url) => {
      urls.push(url)
      if (url.includes('geocoding')) return ok({ results: auroras })
      if (url.includes('/points/')) return ok({ properties: { forecast: 'https://api.weather.gov/f', forecastHourly: 'https://api.weather.gov/h' } })
      if (url.includes('/alerts/')) return alertsFail ? { ok: false, status: 503 } : ok({ features: [{ properties: flag }] })
      return ok({ properties: { periods: url.endsWith('/h') ? hourly : periods } })
    } }
  }
  it('asks again only once the report is 5 minutes old, and never for the place twice', async () => {
    const n = net()
    let t = 0
    const w = createWeather({ fetchFn: n.fetchFn, home: { lat: 40, lon: -105 }, now: () => t })
    expect((await w('aurora')).name).toBe('Aurora, Colorado')
    expect(n.urls).toHaveLength(5)
    await w('aurora')
    expect(n.urls).toHaveLength(5)
    t = 5 * 60000
    await w('aurora')
    expect(n.urls).toHaveLength(8)
  })
  it('unread warnings are reported as unknown, and not kept', async () => {
    const n = net({ alertsFail: true })
    const w = createWeather({ fetchFn: n.fetchFn, home: { lat: 40, lon: -105 }, now: () => 0 })
    expect((await w(null)).alerts).toBeNull()
    await w(null)
    expect(n.urls.filter((u) => u.includes('alerts'))).toHaveLength(2)
  })
  it('no home and no place is null; a failing forecast throws', async () => {
    expect(await createWeather({ home: null, fetchFn: net().fetchFn })(null)).toBeNull()
    await expect(createWeather({ home: { lat: 1, lon: 1 }, fetchFn: async () => ({ ok: false, status: 500 }) })(null)).rejects.toThrow('500')
  })
})
