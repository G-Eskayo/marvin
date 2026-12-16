import { describe, it, expect } from 'vitest'
import { loadEndpoints, resolveEndpoint } from '../mobile-backend/voice_endpoints.js'

describe('Siri doorway contract — the homepod endpoint and device resolution', () => {
  it('homepod endpoint is registered with listen and speak abilities', () => {
    // The Siri doorway Shortcut calls POST /voice with source: 'homepod'.
    // Regression guard: ensure homepod is registered and has both listen and speak abilities.
    // If a future edit removes or misconfigures homepod, this test catches it before the
    // doorway silently breaks on a device.
    const endpoints = loadEndpoints()
    expect(endpoints).toBeDefined()
    expect(typeof endpoints).toBe('object')

    const homepod = endpoints.homepod
    expect(homepod).toBeDefined()
    expect(Array.isArray(homepod.abilities)).toBe(true)
    expect(homepod.abilities).toContain('listen')
    expect(homepod.abilities).toContain('speak')
  })

  it('homepod endpoint resolves correctly via resolveEndpoint', () => {
    // The Siri doorway Shortcut sends source: 'homepod', and the router calls
    // resolveEndpoint(endpoints, payload.source). Regression guard: ensure it resolves
    // correctly and is not accidentally misconfigured.
    const endpoints = loadEndpoints()
    const resolved = resolveEndpoint(endpoints, 'homepod')
    expect(resolved).toBeDefined()
    expect(resolved.name).toBe('homepod')
    expect(resolved.abilities).toContain('listen')
    expect(resolved.abilities).toContain('speak')
  })

  it('unknown or malformed device sources resolve to null', () => {
    // The Siri doorway Shortcut sends source: 'iphone', 'watch', or 'homepod' as the user
    // configured it in Part 0 setup. If a user enters a typo or the Shortcut is misconfigured,
    // the router checks resolveEndpoint() and returns a 403 with SAY.unknownDevice if null.
    // Regression guard: ensure resolveEndpoint properly returns null for unknown sources,
    // triggering the error path.
    const endpoints = loadEndpoints()

    // These should all resolve to null (actual unknown/invalid sources)
    expect(resolveEndpoint(endpoints, 'homepod1')).toBeNull() // typo
    expect(resolveEndpoint(endpoints, 'ipad')).toBeNull() // device not registered
    expect(resolveEndpoint(endpoints, '')).toBeNull() // empty string
    expect(resolveEndpoint(endpoints, null)).toBeNull() // null
    expect(resolveEndpoint(endpoints, undefined)).toBeNull() // undefined

    // Mixed case works because resolveEndpoint lowercases the source
    expect(resolveEndpoint(endpoints, 'HomePod')).toBeDefined()
    expect(resolveEndpoint(endpoints, 'HomePod').name).toBe('homepod')
  })

  it('iphone and watch endpoints are also registered for the Siri doorway', () => {
    // The Siri doorway user configures one of three devices in Part 0: 'iphone', 'watch', 'homepod'.
    // Regression guard: ensure all three are registered.
    const endpoints = loadEndpoints()

    const iphone = resolveEndpoint(endpoints, 'iphone')
    expect(iphone).toBeDefined()
    expect(iphone.name).toBe('iphone')
    expect(iphone.abilities).toContain('listen')
    expect(iphone.abilities).toContain('speak')

    const watch = resolveEndpoint(endpoints, 'watch')
    expect(watch).toBeDefined()
    expect(watch.name).toBe('watch')
    expect(watch.abilities).toContain('listen')
    expect(watch.abilities).toContain('speak')
  })
})

// The spec is what gets built by hand on a phone, so its load-bearing parts are pinned here against the design doc,
// the README and what the voice API actually returns (review round, 2026-12-14).
import { readFileSync } from 'fs'
import { join, dirname } from 'path'
import { fileURLToPath } from 'url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
const SPEC = readFileSync(join(ROOT, 'docs', 'siri-doorway-shortcut-spec.md'), 'utf8')
const DESIGN = readFileSync(join(ROOT, 'docs', 'design', 'pipeline-g-eskayo-marvin-671.md'), 'utf8')
const README = readFileSync(join(ROOT, 'dashboard', 'mobile-backend', 'README.md'), 'utf8')
const exitPattern = () => new RegExp(SPEC.match(/pattern \(Case Sensitive \*\*off\*\*\):\n\s+`([^`]+)`/)[1], 'i')

describe('Siri doorway spec: what the review found, held to the contract', () => {
  it('the exit phrase matches how dictation writes it, and only as the whole utterance', () => {
    const exit = exitPattern()
    for (const said of ["that's all", 'That’s all.', 'thats all', 'That is all', 'Okay, that’s all, thanks.', "that's all for now", ' that is all! ']) {
      expect(exit.test(said), said).toBe(true)
    }
    for (const said of ['is that all the PRs?', "that's all wrong", 'what is all this', 'all', "that's", 'merge them all']) {
      expect(exit.test(said), said).toBe(false)
    }
  })

  it('silence and the exit phrase are both handled before anything is sent', () => {
    const send = SPEC.indexOf('`Get Contents of URL`')
    expect(send).toBeGreaterThan(0)
    expect(SPEC.indexOf('**does not have any value**:\n  - `Speak Text`: `Talk to you later.`')).toBeGreaterThan(0)
    expect(SPEC.indexOf('`Match Text` in `voice_text`')).toBeLessThan(send)
    expect(SPEC.indexOf('`Speak Text`: `Talk to you later.`')).toBeLessThan(send)
  })

  it('the unreachable phrase is exactly the one the design checks for', () => {
    const phrase = DESIGN.match(/speaks exactly "([^"]+)"/)[1]
    expect(phrase).toBe("MARVIN's Mac mini isn't answering")
    expect(SPEC).toContain(`\`Speak Text\`: \`${phrase}.\``)
    expect(SPEC).not.toMatch(/can't reach MARVIN/)
  })

  it('configuration is stored in the Shortcut, never asked at run time', () => {
    const part0 = SPEC.slice(SPEC.indexOf('### Part 0'), SPEC.indexOf('### Part 1'))
    expect(part0.match(/\*\*Step \d\*\*: `Text` →/g)).toHaveLength(3)
    expect(part0).not.toMatch(/\*\*Step \d\*\*: `Ask for/)
    expect(part0).toMatch(/Import Question/)
  })

  it('the loop is bounded and uses only actions Shortcuts has', () => {
    const n = Number(SPEC.match(/`Repeat` \*\*(\d+)\*\* times/)[1])
    expect(n).toBeGreaterThan(1)
    expect(n).toBeLessThanOrEqual(50)
    expect(SPEC).not.toMatch(/Then `Continue`|loop_active/)
  })

  it('a success reply is read from data.speech, as the API and README answer it', () => {
    expect(README).toMatch(/200 \{ "ok": true, "data": \{ [^}]*speech/)
    expect(SPEC).toMatch(/success is `200 \{ "ok": true, "data": \{ "speech": … \} \}`/)
    expect(SPEC).toContain('`Get Dictionary Value` `data`, then `speech` from that')
  })
})
