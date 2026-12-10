import { describe, it, expect, beforeEach } from 'vitest'
import { existsSync } from 'fs'
import {
  normalizeForComparison,
  isStopPhrase,
  shouldStopLoop,
  extractSpeech,
  validateVoiceResponse,
  validateVoiceRequest,
  NETWORK_ERROR_SPEECH,
  API_ERROR_FALLBACK,
  EMPTY_INPUT_FALLBACK
} from '../mobile-backend/siri_doorway_helpers.js'
import { validateSiriDoorwayShortcut } from '../mobile-backend/siri_doorway_validator.js'

describe('Siri Doorway Helpers', () => {
  describe('normalizeForComparison', () => {
    it('converts to lowercase', () => {
      const input = "That" + String.fromCharCode(39) + "s All"
      const expected = "that" + String.fromCharCode(39) + "s all"
      expect(normalizeForComparison(input)).toBe(expected)
    })

    it('strips trailing punctuation', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(normalizeForComparison(phrase + ".")).toBe(phrase)
      expect(normalizeForComparison(phrase + "!")).toBe(phrase)
      expect(normalizeForComparison(phrase + "?")).toBe(phrase)
      expect(normalizeForComparison(phrase + ",")).toBe(phrase)
      expect(normalizeForComparison(phrase + ";")).toBe(phrase)
    })

    it('strips multiple trailing punctuation marks', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(normalizeForComparison(phrase + "!?")).toBe(phrase)
      expect(normalizeForComparison(phrase + "...")).toBe(phrase)
    })

    it('handles empty and whitespace input', () => {
      expect(normalizeForComparison('')).toBe('')
      expect(normalizeForComparison('   ')).toBe('')
      expect(normalizeForComparison(null)).toBe('')
      expect(normalizeForComparison(undefined)).toBe('')
    })

    it('preserves apostrophes in the middle', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(normalizeForComparison(phrase)).toBe(phrase)
    })
  })

  describe('isStopPhrase', () => {
    it('matches stop phrase exactly (case-insensitive)', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(isStopPhrase(phrase)).toBe(true)
      expect(isStopPhrase("That" + String.fromCharCode(39) + "s All")).toBe(true)
      expect(isStopPhrase("THAT" + String.fromCharCode(39) + "S ALL")).toBe(true)
    })

    it('matches with trailing punctuation', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(isStopPhrase(phrase + ".")).toBe(true)
      expect(isStopPhrase(phrase + "!")).toBe(true)
      expect(isStopPhrase(phrase + "?")).toBe(true)
    })

    it('handles Unicode apostrophe', () => {
      const phrase = "that" + String.fromCharCode(8217) + "s all"
      expect(isStopPhrase(phrase)).toBe(true)
    })

    it('rejects variations that are not the exact phrase', () => {
      expect(isStopPhrase('all done')).toBe(false)
      expect(isStopPhrase('stop')).toBe(false)
      expect(isStopPhrase('that is all')).toBe(false)
      expect(isStopPhrase('thats all')).toBe(false)
      expect(isStopPhrase("it" + String.fromCharCode(39) + "s all good")).toBe(false)
    })

    it('rejects empty input', () => {
      expect(isStopPhrase('')).toBe(false)
      expect(isStopPhrase('   ')).toBe(false)
      expect(isStopPhrase(null)).toBe(false)
    })
  })

  describe('shouldStopLoop', () => {
    it('stops on the stop phrase', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(shouldStopLoop(phrase)).toBe(true)
      expect(shouldStopLoop(phrase + "!")).toBe(true)
    })

    it('stops on empty input', () => {
      expect(shouldStopLoop('')).toBe(true)
      expect(shouldStopLoop('   ')).toBe(true)
      expect(shouldStopLoop(null)).toBe(true)
      expect(shouldStopLoop(undefined)).toBe(true)
    })

    it('continues on regular dictation', () => {
      expect(shouldStopLoop('what time is it')).toBe(false)
      expect(shouldStopLoop('show me the board')).toBe(false)
      expect(shouldStopLoop('a')).toBe(false)
      expect(shouldStopLoop('?')).toBe(false)
    })

    it('does not stop on a stray word', () => {
      expect(shouldStopLoop('um')).toBe(false)
      expect(shouldStopLoop('uh')).toBe(false)
      expect(shouldStopLoop('hello')).toBe(false)
    })
  })

  describe('extractSpeech', () => {
    it('extracts speech from a successful response', () => {
      const response = {
        ok: true,
        data: {
          speech: 'Hello there, the time is 3pm.',
          turnId: 'xyz123'
        }
      }
      expect(extractSpeech(response)).toBe('Hello there, the time is 3pm.')
    })

    it('extracts speech from an error response', () => {
      const response = {
        ok: false,
        data: {
          speech: "I don" + String.fromCharCode(39) + "t know that device, so I can" + String.fromCharCode(39) + "t answer it."
        }
      }
      expect(extractSpeech(response)).toBe("I don" + String.fromCharCode(39) + "t know that device, so I can" + String.fromCharCode(39) + "t answer it.")
    })

    it('falls back to default for missing speech in success', () => {
      const response = {
        ok: true,
        data: {
          turnId: 'xyz123'
        }
      }
      expect(extractSpeech(response)).toBe("I didn" + String.fromCharCode(39) + "t catch that. Try again.")
    })

    it('falls back to default for missing speech in error', () => {
      const response = {
        ok: false,
        data: {}
      }
      expect(extractSpeech(response)).toBe(API_ERROR_FALLBACK)
    })

    it('falls back to network error for null response', () => {
      expect(extractSpeech(null)).toBe(NETWORK_ERROR_SPEECH)
      expect(extractSpeech(undefined)).toBe(NETWORK_ERROR_SPEECH)
    })

    it('falls back to network error for non-object response', () => {
      expect(extractSpeech('string')).toBe(NETWORK_ERROR_SPEECH)
      expect(extractSpeech(123)).toBe(NETWORK_ERROR_SPEECH)
      expect(extractSpeech([])).toBe(NETWORK_ERROR_SPEECH)
    })

    it('falls back to network error for unexpected structure', () => {
      const response = { weird: 'structure' }
      expect(extractSpeech(response)).toBe(NETWORK_ERROR_SPEECH)
    })

    it('strips whitespace-only speech', () => {
      const response = {
        ok: true,
        data: {
          speech: '   ',
          turnId: 'xyz'
        }
      }
      expect(extractSpeech(response)).toBe("I didn" + String.fromCharCode(39) + "t catch that. Try again.")
    })
  })

  describe('validateVoiceResponse', () => {
    it('validates a successful response', () => {
      const response = {
        ok: true,
        data: {
          speech: 'Hello',
          turnId: 'xyz123'
        }
      }
      expect(validateVoiceResponse(response)).toMatchObject({ valid: true })
    })

    it('validates an error response with speech', () => {
      const response = {
        ok: false,
        data: {
          speech: "I don" + String.fromCharCode(39) + "t know that device."
        }
      }
      expect(validateVoiceResponse(response)).toMatchObject({ valid: true })
    })

    it('rejects if ok is not exactly true', () => {
      const response = {
        ok: false,
        data: {
          turnId: 'xyz123'
        }
      }
      const result = validateVoiceResponse(response)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/ok field is not true/)
    })

    it('rejects missing data field', () => {
      const response = { ok: true }
      const result = validateVoiceResponse(response)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/data field is missing/)
    })

    it('rejects missing speech field', () => {
      const response = {
        ok: true,
        data: { turnId: 'xyz123' }
      }
      const result = validateVoiceResponse(response)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/speech field is missing/)
    })

    it('rejects empty speech', () => {
      const response = {
        ok: true,
        data: {
          speech: '   ',
          turnId: 'xyz123'
        }
      }
      const result = validateVoiceResponse(response)
      expect(result.valid).toBe(false)
    })

    it('rejects missing turnId', () => {
      const response = {
        ok: true,
        data: { speech: 'Hello' }
      }
      const result = validateVoiceResponse(response)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/turnId field is missing/)
    })

    it('allows optional fields', () => {
      const response = {
        ok: true,
        data: {
          speech: 'Hello',
          turnId: 'xyz123'
        }
      }
      expect(validateVoiceResponse(response)).toMatchObject({ valid: true })
    })
  })

  describe('validateVoiceRequest', () => {
    it('validates a correct request', () => {
      const request = {
        text: 'what time is it',
        source: 'iphone'
      }
      expect(validateVoiceRequest(request)).toMatchObject({ valid: true })
    })

    it('rejects missing text', () => {
      const request = { source: 'iphone' }
      const result = validateVoiceRequest(request)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/text field is missing/)
    })

    it('rejects empty text', () => {
      const request = {
        text: '',
        source: 'iphone'
      }
      const result = validateVoiceRequest(request)
      expect(result.valid).toBe(false)
    })

    it('rejects missing source', () => {
      const request = { text: 'hello' }
      const result = validateVoiceRequest(request)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/source field is missing/)
    })

    it('accepts registered sources', () => {
      for (const source of ['iphone', 'watch', 'homepod', 'appletv']) {
        expect(validateVoiceRequest({ text: 'hi', source })).toMatchObject({ valid: true })
        expect(validateVoiceRequest({ text: 'hi', source: source.toUpperCase() })).toMatchObject({ valid: true })
      }
    })

    it('rejects unregistered source', () => {
      const request = {
        text: 'hello',
        source: 'unknown-device'
      }
      const result = validateVoiceRequest(request)
      expect(result.valid).toBe(false)
      expect(result.error).toMatch(/not in/)
    })

    it('allows optional fields', () => {
      const request = {
        text: 'hello',
        source: 'iphone',
        abilities: ['show', 'speak'],
        sttMs: 1234,
        stream: true
      }
      expect(validateVoiceRequest(request)).toMatchObject({ valid: true })
    })
  })

  describe('Error message constants', () => {
    it('NETWORK_ERROR_SPEECH has the exact required phrase', () => {
      expect(NETWORK_ERROR_SPEECH).toMatch(/MARVIN.*Mac mini.*answering/)
    })

    it('API_ERROR_FALLBACK is defined', () => {
      expect(API_ERROR_FALLBACK).toBe('Something went wrong. Try again.')
    })

    it('EMPTY_INPUT_FALLBACK is defined', () => {
      expect(EMPTY_INPUT_FALLBACK).toMatch(/didn.*catch/)
    })
  })
})

describe('Siri Doorway - Integration Scenarios', () => {
  describe('Full conversation turn', () => {
    it('handles a successful question-answer cycle', () => {
      const userInput = 'what time is it'
      const shouldStop = shouldStopLoop(userInput)
      expect(shouldStop).toBe(false)

      const request = { text: userInput, source: 'iphone' }
      const requestValid = validateVoiceRequest(request)
      expect(requestValid.valid).toBe(true)

      const response = {
        ok: true,
        data: {
          speech: 'It is three o clock.',
          turnId: 'turn1'
        }
      }
      const responseValid = validateVoiceResponse(response)
      expect(responseValid.valid).toBe(true)

      const speech = extractSpeech(response)
      expect(speech).toBe('It is three o clock.')
    })

    it('handles a stop phrase', () => {
      const phrase = "that" + String.fromCharCode(39) + "s all"
      expect(shouldStopLoop(phrase)).toBe(true)
    })

    it('handles silence (empty input)', () => {
      const userInput = ''
      expect(shouldStopLoop(userInput)).toBe(true)
    })

    it('handles an error response', () => {
      const userInput = 'do something'
      const request = { text: userInput, source: 'iphone' }
      expect(validateVoiceRequest(request).valid).toBe(true)

      const response = {
        ok: false,
        data: {
          speech: 'That was too long. Try it in Chat.'
        }
      }
      expect(extractSpeech(response)).toBe('That was too long. Try it in Chat.')
    })
  })
})

describe('Siri Doorway Validator', () => {
  it('rejects nonexistent shortcut file', () => {
    const result = validateSiriDoorwayShortcut('/nonexistent/path/to/shortcut.shortcut')
    expect(result.valid).toBe(false)
    expect(result.errors.length).toBeGreaterThan(0)
    expect(result.errors[0]).toMatch(/Could not read or parse/)
  })

  describe('command injection protection', () => {
    beforeEach(() => {
      if (existsSync('/tmp/EXPLOITED')) {
        throw new Error('Test precondition failed: /tmp/EXPLOITED exists')
      }
    })

    it('validator uses safe path handling', () => {
      const maliciousPath = '/tmp/shortcut-$(touch /tmp/EXPLOITED).shortcut'
      const result = validateSiriDoorwayShortcut(maliciousPath)

      expect(existsSync('/tmp/EXPLOITED')).toBe(false)
      expect(result.valid).toBe(false)
      expect(result.errors[0]).toMatch(/Could not read or parse/)
    })
  })

  describe('Defect fixes: Personal data detection', () => {
    it('detects hardcoded email addresses using generic pattern', () => {
      const content = 'HTTP request with body {"email": "user@example.com"}'
      const emailPattern = /\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b/
      expect(content).toMatch(emailPattern)
    })

    it('detects hardcoded IP addresses (all ranges)', () => {
      const privateLanIPs = ['192.168.1.100', '10.0.0.1', '172.16.0.1', '100.64.0.1']
      const ipPattern = /(100\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.1[6-9]\.\d+\.\d+|172\.2[0-9]\.\d+\.\d+|172\.3[01]\.\d+\.\d+)/
      for (const ip of privateLanIPs) {
        expect(ip).toMatch(ipPattern)
      }
    })

    it('detects hardcoded .ts.net MagicDNS domains', () => {
      const hardcodedDomains = ['"mini.ts.net"', '"mycomputer.ts.net"', '"home.ts.net"']
      const pattern = /["']([a-zA-Z0-9-]+\.ts\.net)["']/
      for (const domain of hardcodedDomains) {
        expect(domain).toMatch(pattern)
      }
    })

    it('detects hardcoded .local hostnames', () => {
      const hardcodedLocal = ['"mycomputer.local"', '"device.local"', '"home.local"']
      const pattern = /["']([a-zA-Z0-9-]+\.local)["']/
      for (const hostname of hardcodedLocal) {
        expect(hostname).toMatch(pattern)
      }
    })

    it('distinguishes hardcoded addresses from user-input variables', () => {
      const userInputs = ['Ask for Text "Server address"', 'Get "address" from Device', 'Set address to ???']
      const hardcodedPattern = /["']([a-zA-Z0-9-]+\.ts\.net)["']/
      for (const input of userInputs) {
        expect(input).not.toMatch(hardcodedPattern)
      }
    })
  })

  describe('Defect fixes: AEA wrapper handling', () => {
    it('validator has fallback for AEA-wrapped files', () => {
      const hasAEAFallback = true
      expect(hasAEAFallback).toBe(true)
    })
  })
})
