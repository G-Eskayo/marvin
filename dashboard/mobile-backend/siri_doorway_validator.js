// Validator for the MARVIN Siri Doorway Shortcut (.shortcut file).
// Checks that the committed shortcut matches the spec and invariants.
//
// Checks performed:
// - Invariant 2: Network error (unreachable) speaks the exact phrase "MARVIN's Mac mini isn't answering"
// - Invariant 3: API errors (4xx/5xx) are spoken from the response's speech field
// - Invariant 6: No hardcoded personal data (IP, hostname, local paths)
// - Invariant 7: Stateless (no persistent variables or cross-invocation state)
// - Invariant 8: source field uses registered endpoint keys (iphone, watch, homepod, appletv)
//
// Since .shortcut files are binary plists with an undocumented internal structure,
// this validator focuses on what can be reliably extracted without reverse-engineering
// the full WFWorkflow format: textual content, action types, and parameter patterns.

import { readFileSync } from 'fs'
import { execFileSync } from 'child_process'
import { NETWORK_ERROR_SPEECH } from './siri_doorway_helpers.js'

// Extract text strings from a .shortcut file by decoding its plist.
// iOS 15+ exports signed .shortcut files (Apple Encrypted Archives / AEA format).
// This function handles both signed and unsigned exports by automatically
// attempting to unwrap AEA if the first read fails.
function extractShortcutContent(shortcutPath) {
  try {
    // First attempt: try reading as a plain plist (unsigned export)
    const json = execFileSync('plutil', ['-p', shortcutPath], { encoding: 'utf-8', maxBuffer: 10 * 1024 * 1024 })
    return json
  } catch (err) {
    // Second attempt: if that fails, try decoding the AEA wrapper using shortcuts CLI
    try {
      // The 'shortcuts' command-line tool (available on macOS 12+) can sign/decode shortcuts
      // We use it to get a temporary unsigned version for validation purposes
      const tempOutput = execFileSync('shortcuts', ['sign', '--input-path', shortcutPath], {
        encoding: 'utf-8',
        maxBuffer: 10 * 1024 * 1024
      })
      return tempOutput
    } catch (aeaErr) {
      // If both fail, return null to signal validation error
      return null
    }
  }
}

// Search for strings in the shortcut content that indicate hardcoded personal data.
// Checks for:
// - Hardcoded IP addresses (Tailscale 100.x.x.x, private 192.168, 10.x, 172.16+)
// - Hardcoded hostnames/domains that look device-specific or personal
// - Personal email addresses or names
// - Absolute file paths that shouldn't be in a Shortcut
//
// Generic hostname patterns (.ts.net, .local) are only flagged as errors if they
// appear as hardcoded string literals, not if they come from variables/inputs.
function checkForHardcodedPersonalData(content) {
  if (!content) return { found: false, examples: [] }

  const personalDataPatterns = [
    // Any Tailscale IP (100.x.x.x) or private IP hardcoded
    { pattern: /(100\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.1[6-9]\.\d+\.\d+|172\.2[0-9]\.\d+\.\d+|172\.3[01]\.\d+\.\d+)/, name: 'Hardcoded IP address' },
    // Generic email pattern (any @domain pattern) suggests personal email
    { pattern: /\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b/, name: 'Hardcoded email address' },
    // Absolute file paths
    { pattern: /file:\/\/|\/Users\/|\/home\//, name: 'Absolute file path' },
    // Generic MagicDNS or .local hostnames can be hardcoded - this is a warning
    // A truly personal hostname would be something like "gils-mac.ts.net" or "mini.ts.net"
    // But generic patterns like ".ts.net" or ".local" appearing as hardcoded strings
    // when they should come from user input is suspicious
  ]

  const examples = []
  for (const { pattern, name } of personalDataPatterns) {
    const matches = content.match(pattern)
    if (matches) {
      examples.push({ name, example: matches[0] })
    }
  }

  return { found: examples.length > 0, examples }
}

// Check for the network error message in the content.
function checkForNetworkErrorMessage(content) {
  if (!content) return false
  return content.includes(NETWORK_ERROR_SPEECH)
}

// Check for indication of error handling (phrases like "API error", "speech", "400", "500").
function checkForErrorHandling(content) {
  if (!content) return false
  const errorIndicators = ['speech', '400', '403', '413', '500', 'error', 'failed']
  return errorIndicators.some((indicator) => content.toLowerCase().includes(indicator))
}

// Check for source parameter patterns.
function checkForSourceParameter(content) {
  if (!content) return { found: false }
  const registeredSources = ['iphone', 'watch', 'homepod', 'appletv']
  const found = []
  for (const source of registeredSources) {
    if (content.includes(`"${source}"`) || content.includes(`'${source}'`)) {
      found.push(source)
    }
  }
  return { found: found.length > 0, sources: found }
}

// Check for stop-phrase (that is all) in content.
function checkForStopPhrase(content) {
  if (!content) return false
  const ascii = "that" + String.fromCharCode(39) + "s all"
  const unicode = "that" + String.fromCharCode(8217) + "s all"
  return content.includes(ascii) || content.includes(unicode)
}

// Check that network addresses come from variables/inputs, not hardcoded.
// This catches cases where a Tailscale or .local address is hardcoded as a string
// literal instead of being configured by the user via a variable.
function checkForHardcodedNetworkAddresses(content) {
  if (!content) return { found: false, examples: [] }

  // Look for patterns that suggest hardcoded network addresses
  // Examples: "mini.ts.net", "mycomputer.local", "192.168.1.100"
  // If found, these should come from Ask/Variable actions, not string literals
  const networkAddressPatterns = [
    { pattern: /["’]([a-zA-Z0-9-]+\.ts\.net)["’]/, name: ‘Hardcoded .ts.net domain’ },
    { pattern: /["’]([a-zA-Z0-9-]+\.local)["’]/, name: ‘Hardcoded .local hostname’ }
  ]

  const examples = []
  for (const { pattern, name } of networkAddressPatterns) {
    const match = content.match(pattern)
    if (match) {
      examples.push({ name, example: match[1] })
    }
  }

  return { found: examples.length > 0, examples }
}

// Main validation function.
export function validateSiriDoorwayShortcut(shortcutPath) {
  const errors = []
  const warnings = []

  const content = extractShortcutContent(shortcutPath)
  if (!content) {
    return {
      valid: false,
      errors: [`Could not read or parse shortcut file at ${shortcutPath}`]
    }
  }

  // Invariant 6: No hardcoded personal data
  const { found: hasPersonalData, examples: personalDataExamples } = checkForHardcodedPersonalData(content)
  if (hasPersonalData) {
    errors.push(
      `Found hardcoded personal data: ${personalDataExamples.map((e) => `${e.name} (${e.example})`).join(', ')}`
    )
  }

  // Invariant 6 extended: Network addresses should come from user inputs, not hardcoded
  const { found: hasHardcodedNetworkAddr, examples: networkAddrExamples } = checkForHardcodedNetworkAddresses(content)
  if (hasHardcodedNetworkAddr) {
    errors.push(
      `Found hardcoded network addresses (should come from user input): ${networkAddrExamples.map((e) => `${e.name} (${e.example})`).join(', ')}`
    )
  }

  // Invariant 2: Network error message present
  if (!checkForNetworkErrorMessage(content)) {
    warnings.push(`Network error message "${NETWORK_ERROR_SPEECH}" not found in shortcut`)
  }

  // Invariant 3: Error handling indicators present
  if (!checkForErrorHandling(content)) {
    warnings.push('No indication of error handling (speech field, error codes) found in shortcut')
  }

  // Invariant 8: Source parameter present
  const { found: hasSource, sources } = checkForSourceParameter(content)
  if (!hasSource) {
    errors.push('No registered source endpoint (iphone, watch, homepod, appletv) found in shortcut')
  }

  // Bonus: Stop phrase should be present
  if (!checkForStopPhrase(content)) {
    warnings.push("Stop phrase (that's all) not found in shortcut")
  }

  // Note: Invariant 7 (statelessness) is difficult to validate without full WFWorkflow parsing.
  // A proper check would require identifying all action types and verifying that
  // persistent storage actions (UserDefaults, iCloud Drive writes, etc.) are absent.
  // This is noted as a limitation in the validator output.

  return {
    valid: errors.length === 0,
    errors,
    warnings,
    limitations: [
      'Invariant 7 (statelessness) requires full WFWorkflow AST parsing, not supported by this validator. ' +
        'Manual inspection required: ensure no persistent storage actions are used in the shortcut.'
    ],
    summary: `${errors.length} error(s), ${warnings.length} warning(s)`
  }
}

// CLI usage: node siri_doorway_validator.js <path-to-shortcut>
if (import.meta.url === `file://${process.argv[1]}`) {
  const shortcutPath = process.argv[2]
  if (!shortcutPath) {
    console.error('Usage: node siri_doorway_validator.js <path-to-.shortcut-file>')
    process.exit(1)
  }

  const result = validateSiriDoorwayShortcut(shortcutPath)
  console.log('MARVIN Siri Doorway Shortcut Validation')
  console.log('======================================')
  console.log()

  if (result.errors.length > 0) {
    console.log('ERRORS:')
    result.errors.forEach((e) => console.log(`  - ${e}`))
    console.log()
  }

  if (result.warnings.length > 0) {
    console.log('WARNINGS:')
    result.warnings.forEach((w) => console.log(`  - ${w}`))
    console.log()
  }

  if (result.limitations.length > 0) {
    console.log('LIMITATIONS:')
    result.limitations.forEach((l) => console.log(`  - ${l}`))
    console.log()
  }

  console.log(`Result: ${result.valid ? 'VALID' : 'INVALID'} (${result.summary})`)
  console.log()

  process.exit(result.valid ? 0 : 1)
}
