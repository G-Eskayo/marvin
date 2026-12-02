/**
 * ETag caching wrapper for gh API list calls, mirroring the Python implementation.
 *
 * Wraps a gh function to add conditional-GET caching for issue/PR list calls.
 * On cache hit (304 Not Modified), returns the cached body without a network round-trip.
 *
 * Usage:
 *   const cachedGh = wrapGhWithEtagCache(gh)
 *   const issues = await cachedGh(['issue', 'list', '--repo', 'owner/repo', '--json', '...'])
 */

import crypto from 'crypto'
import fs from 'fs'
import path from 'path'
import os from 'os'

export let CACHE_DIR = path.join(os.homedir(), '.claude', 'gh-etag-cache')

let _overrideCacheDir = null

export function _setCacheDirForTest(dir) {
  _overrideCacheDir = dir
}

function getCacheDir() {
  return _overrideCacheDir !== null ? _overrideCacheDir : CACHE_DIR
}

export function wrapGhWithEtagCache(ghFn) {
  async function cachedGh(args) {
    // Only cache `gh issue list` and `gh pr list` calls; pass through others.
    if (!isListCall(args)) {
      return ghFn(args)
    }

    const restPath = buildRestPath(args)
    if (!restPath) return ghFn(args)

    const cached = readCache(restPath)

    // Build the gh call with If-None-Match header if we have a cached etag
    const callArgs = [...args]
    if (cached?.etag) {
      // Insert --include to get headers, then -H with the If-None-Match value
      callArgs.splice(2, 0, '--include', '-H', `If-None-Match: ${cached.etag}`)
    } else if (!cached?.etag) {
      // No cache or cache without etag; add --include to get headers for the first time
      callArgs.splice(2, 0, '--include')
    }

    try {
      const response = await ghFn(callArgs)
      return parseResponse(response, restPath, cached)
    } catch (err) {
      // On error, return the cached body if available, otherwise re-throw
      if (cached?.body) {
        return cached.body
      }
      throw err
    }
  }

  return cachedGh
}

function isListCall(args) {
  if (!Array.isArray(args) || args.length < 3) return false
  if (args[0] !== 'issue' && args[0] !== 'pr') return false
  if (args[1] !== 'list') return false
  return true
}

function buildRestPath(args) {
  // Extract the --repo value and build the REST API path.
  // gh issue list --repo owner/repo --json ... becomes
  // repos/owner/repo/issues?state=...&per_page=...
  if (!Array.isArray(args)) return null

  let repo = null
  let state = 'open'
  let limit = 200

  for (let i = 0; i < args.length - 1; i++) {
    if (args[i] === '--repo') repo = args[i + 1]
    if (args[i] === '--state') state = args[i + 1]
    if (args[i] === '--limit') limit = parseInt(args[i + 1], 10) || 200
  }

  if (!repo) return null

  // Match the Python path format
  const command = args[0] === 'pr' ? 'pulls' : 'issues'
  return `repos/${repo}/${command}?state=${state}&per_page=${limit}&sort=created`
}

function cachePath(restPath) {
  const sha = crypto.createHash('sha1').update(restPath).digest('hex')
  return path.join(getCacheDir(), sha)
}

function readCache(restPath) {
  try {
    const path_ = cachePath(restPath)
    if (!fs.existsSync(path_)) return null
    const data = JSON.parse(fs.readFileSync(path_, 'utf8'))
    if (!data || typeof data !== 'object' || !Array.isArray(data.body)) return null
    return data
  } catch {
    return null
  }
}

function writeCache(restPath, etag, body) {
  try {
    fs.mkdirSync(getCacheDir(), { recursive: true })
    const path_ = cachePath(restPath)
    const temp = path_ + '.tmp'
    const data = {
      etag,
      body,
      fetched_at: new Date().toISOString()
    }
    fs.writeFileSync(temp, JSON.stringify(data))
    fs.renameSync(temp, path_)
  } catch {
    // Ignore cache write failures; response is still valid
  }
}

function parseResponse(response, restPath, cached) {
  // Parse the response which may include headers (--include format).
  // Format: HTTP/1.1 200 OK\nheader: value\n\n[json body]
  // or:     HTTP/1.1 304 Not Modified\netag: "value"\n\n

  if (!response || typeof response !== 'string') {
    if (cached?.body) return cached.body
    throw new Error('Invalid response from gh')
  }

  const lines = response.split('\n')
  if (lines.length === 0) {
    if (cached?.body) return cached.body
    throw new Error('Empty response from gh')
  }

  const statusLine = lines[0]

  // Check for 304 Not Modified
  if (statusLine.includes('304')) {
    if (cached?.body) return cached.body
    throw new Error('304 Not Modified but no cache')
  }

  // Find blank line separating headers from body
  let bodyStart = 1
  for (let i = 1; i < lines.length; i++) {
    if (lines[i].trim() === '') {
      bodyStart = i + 1
      break
    }
  }

  // Extract body and parse as JSON
  const bodyText = lines.slice(bodyStart).join('\n').trim()
  if (!bodyText) {
    if (cached?.body) return cached.body
    throw new Error('No body in response')
  }

  let body
  try {
    body = JSON.parse(bodyText)
  } catch {
    if (cached?.body) return cached.body
    throw new Error('Invalid JSON in response')
  }

  if (!Array.isArray(body)) {
    if (cached?.body) return cached.body
    throw new Error('Response body is not an array')
  }

  // Extract ETag from headers (case-insensitive)
  let etag = null
  for (let i = 1; i < bodyStart - 1; i++) {
    if (lines[i].toLowerCase().startsWith('etag:')) {
      etag = lines[i].substring(5).trim()
      break
    }
  }

  // Cache the response if we got an etag
  if (etag && statusLine.includes('200')) {
    writeCache(restPath, etag, body)
  }

  return body
}

/**
 * Inject a safe field set guard that passes through anything that can't be losslessly remapped.
 * Currently a no-op since we don't remap fields, but kept for forward compatibility.
 */
export function remapIssueField(issue) {
  // No remapping needed for the current list fields
  return issue
}
