#!/usr/bin/env node
// Quick verification of hidden capture logic without building

import { isEvidenceCapture, isEvidenceVisible, hiddenCapture } from './electron/main/capture_mode.js'

const tests = [
  {
    name: 'Normal operation (no capture)',
    env: {},
    expected: { capture: false, visible: false, hidden: false }
  },
  {
    name: 'Evidence capture with visible window',
    env: { MARVIN_EVIDENCE_CAPTURE: '1', MARVIN_EVIDENCE_VISIBLE: '1' },
    expected: { capture: true, visible: true, hidden: false }
  },
  {
    name: 'Evidence capture with hidden window',
    env: { MARVIN_EVIDENCE_CAPTURE: '1' },
    expected: { capture: true, visible: false, hidden: true }
  },
  {
    name: 'Evidence capture with hidden window (explicit)',
    env: { MARVIN_EVIDENCE_CAPTURE: '1', MARVIN_EVIDENCE_VISIBLE: '0' },
    expected: { capture: true, visible: false, hidden: true }
  },
  {
    name: 'Only visible flag set',
    env: { MARVIN_EVIDENCE_VISIBLE: '1' },
    expected: { capture: false, visible: true, hidden: false }
  }
]

let passed = 0
let failed = 0

for (const test of tests) {
  const actual = {
    capture: isEvidenceCapture(test.env),
    visible: isEvidenceVisible(test.env),
    hidden: hiddenCapture(test.env)
  }

  const matches = JSON.stringify(actual) === JSON.stringify(test.expected)
  if (matches) {
    console.log(`✓ ${test.name}`)
    passed++
  } else {
    console.log(`✗ ${test.name}`)
    console.log(`  Expected: ${JSON.stringify(test.expected)}`)
    console.log(`  Actual:   ${JSON.stringify(actual)}`)
    failed++
  }
}

console.log(`\n${passed} passed, ${failed} failed`)
process.exit(failed > 0 ? 1 : 0)
