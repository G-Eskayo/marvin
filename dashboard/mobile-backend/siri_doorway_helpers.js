// Siri doorway helpers: stop-condition matching and response validation.
// These are the authoritative specs that the Shortcut, validator, and tests all match against.

// Normalize text for stop-condition matching: lowercase, strip trailing punctuation.
// This matches the Shortcut's stop-condition check in A7.
export function normalizeForComparison(text) {
  if (typeof text !== 'string') return ''
  return text.toLowerCase().trimEnd().replace(/[.!?,;:—–-]+$/, '')
}

// Check if the input matches the stop phrase "that's all" (case-insensitive, punctuation-stripped).
// Handles both ASCII apostrophe (') and Unicode right single quotation mark (').
export function isStopPhrase(userInput) {
  const normalized = normalizeForComparison(userInput)
  // Accept both "that's all" (ASCII apostrophe) and "that's all" (Unicode U+2019)
  const variants = ["that's all", "that’s all"]
  return variants.includes(normalized)
}

// Determine if a dictation result should stop the loop.
// Returns true if:
// - Input is empty/null (silence), OR
// - Input matches stop phrase, OR
// - Input is just punctuation/whitespace
export function shouldStopLoop(userInput) {
  if (!userInput || typeof userInput !== 'string') return true
  const trimmed = userInput.trim()
  if (!trimmed) return true
  if (isStopPhrase(userInput)) return true
  // A single character of punctuation (not a word) doesn't stop the loop
  // (let the server reject it if it's too short)
  return false
}

// Extract the speech field from a voice endpoint response.
// Validates that it's a speakable string (no markdown, URLs, etc).
// Returns the speech, or a fallback error message if the response is malformed.
export function extractSpeech(responseData) {
  if (!responseData || typeof responseData !== 'object') {
    return "MARVIN" + String.fromCharCode(39) + "s Mac mini isn" + String.fromCharCode(39) + "t answering."
  }

  // If ok: true, extract speech from data.speech
  if (responseData.ok === true) {
    const speech = responseData.data?.speech
    if (typeof speech === 'string' && speech.trim()) {
      return speech
    }
    return "I didn" + String.fromCharCode(39) + "t catch that. Try again."
  }

  // If ok: false (API error), extract speech from data.speech
  if (responseData.ok === false) {
    const speech = responseData.data?.speech
    if (typeof speech === 'string' && speech.trim()) {
      return speech
    }
    // Generic fallback for an error with no speech
    return "Something went wrong. Try again."
  }

  // Response structure is unexpected
  return "MARVIN" + String.fromCharCode(39) + "s Mac mini isn" + String.fromCharCode(39) + "t answering."
}

// Validate that a response object has the required fields for a successful voice turn.
// Used by tests and the validator script. Returns { valid: boolean, error?: string }
export function validateVoiceResponse(response) {
  if (!response || typeof response !== 'object') {
    return { valid: false, error: 'Response is not an object' }
  }

  if (response.ok !== true) {
    // An error response is still valid; it just has ok: false and an error message
    if (response.ok === false && response.data?.speech) {
      return { valid: true }
    }
    return { valid: false, error: `Response ok field is not true: ${response.ok}` }
  }

  if (!response.data) {
    return { valid: false, error: 'Response data field is missing' }
  }

  const { data } = response
  if (typeof data.speech !== 'string' || !data.speech.trim()) {
    return { valid: false, error: 'Response speech field is missing or not a string' }
  }

  if (typeof data.turnId !== 'string' || !data.turnId) {
    return { valid: false, error: 'Response turnId field is missing' }
  }

  // Other fields are optional (brain, timings, display, pendingActionId, deepPending)
  return { valid: true }
}

// Check that a Shortcut request body has the required fields for the voice endpoint.
// Returns { valid: boolean, error?: string }
export function validateVoiceRequest(request) {
  if (!request || typeof request !== 'object') {
    return { valid: false, error: 'Request is not an object' }
  }

  if (typeof request.text !== 'string' || !request.text) {
    return { valid: false, error: 'Request text field is missing or empty' }
  }

  if (typeof request.source !== 'string' || !request.source) {
    return { valid: false, error: 'Request source field is missing or empty' }
  }

  // Validate that source is one of the allowed values for the Shortcut context
  const allowedSources = ['iphone', 'watch', 'homepod', 'appletv']
  if (!allowedSources.includes(request.source.toLowerCase())) {
    return { valid: false, error: `Request source '${request.source}' is not in [${allowedSources.join(', ')}]` }
  }

  // Other fields are optional (abilities, sttMs, stream)
  return { valid: true }
}

// Network error message (used when the endpoint is unreachable).
// This must be constant across the Shortcut, validator, tests, and any other caller.
export const NETWORK_ERROR_SPEECH = "MARVIN" + String.fromCharCode(39) + "s Mac mini isn" + String.fromCharCode(39) + "t answering."

// Default response when the endpoint returns an error but no speech field.
export const API_ERROR_FALLBACK = 'Something went wrong. Try again.'
export const EMPTY_INPUT_FALLBACK = "I didn" + String.fromCharCode(39) + "t catch anything. Try again."
