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
