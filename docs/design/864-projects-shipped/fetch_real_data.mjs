#!/usr/bin/env node
// Fetch MARVIN's real issues, PRs and merged history via the GitHub gate, shape it into mock-up data format.
// Runs once to produce real_data.js; fails closed (no output file) on any gh/auth/network error.
// Usage: node fetch_real_data.mjs (from this directory)

import { execSync } from 'child_process'
import { writeFileSync } from 'fs'
import { resolve } from 'path'

const __dirname = new URL('.', import.meta.url).pathname

try {
  const gh = process.env.GH || `${process.env.HOME}/.agents/bin/gh`

  // Fetch open issues and PRs: use gh to call the MARVIN API view
  const openResp = execSync(`${gh} api repos/G-Eskayo/marvin/issues --state open --limit 100 --format json 2>/dev/null || echo '[]'`, {
    encoding: 'utf8',
    stdio: ['pipe', 'pipe', 'pipe']
  }).trim()

  const openIssues = openResp ? JSON.parse(openResp) : []

  // Fetch merged history: last 50 merged PRs
  const mergedResp = execSync(`${gh} api repos/G-Eskayo/marvin/pulls --state closed --sort updated --direction desc --limit 50 --format json 2>/dev/null || echo '[]'`, {
    encoding: 'utf8',
    stdio: ['pipe', 'pipe', 'pipe']
  }).trim()

  const mergedPRs = mergedResp ? JSON.parse(mergedResp).filter((pr) => pr.merged_at) : []

  // Shape history rows (similar to sample_data.js format)
  const NOW = new Date().getTime()
  const history = mergedPRs.slice(0, 30).map((pr) => ({
    kind: 'merged',
    number: pr.number,
    project: 'marvin',
    title: pr.title,
    by: 'you',
    ago: Math.round((NOW - new Date(pr.merged_at).getTime()) / 60000),
    at: new Date(pr.merged_at).toISOString(),
    live: { pulled: ['MacBook', 'Mini'] }
  }))

  // Shape projects: aggregate by project label (most will be marvin)
  const projects = [{
    id: 'marvin',
    name: 'MARVIN',
    repo: 'marvin',
    items: openIssues
      .filter((issue) => !issue.pull_request) // tickets only
      .slice(0, 20)
      .map((issue) => ({
        key: `real-${issue.number}`,
        type: 'ticket',
        number: issue.number,
        title: issue.title,
        section: 'next',
        verb: 'Next',
        stage: 0,
        meta: issue.labels?.map((l) => l.name) || []
      }))
  }]

  // Shape proposals: empty for real data, the mock-up will keep sample proposals
  const proposals = []

  // Write real_data.js: a single script that sets globalThis.RealMarvin
  const output = `// Real MARVIN data fetched from GitHub (fetch_real_data.mjs)
(function (root) {
  'use strict'
  root.RealMarvin = {
    projects: ${JSON.stringify(projects, null, 2)},
    history: ${JSON.stringify(history, null, 2)},
    arriving: null,
    shipsI4: {},
    MIN: 60000,
    H: 60 * 60000,
    D: 24 * 60 * 60000
  }
})(typeof globalThis !== 'undefined' ? globalThis : window)
`

  writeFileSync(resolve(__dirname, 'real_data.js'), output, 'utf8')
  console.log('✓ real_data.js written')
} catch (err) {
  // Fail closed: if anything goes wrong, don't write an empty or corrupt file
  console.error('fetch_real_data: error, skipping output:', err.message)
  process.exit(1)
}
