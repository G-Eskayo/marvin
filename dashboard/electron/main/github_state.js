import { readFileSync } from 'fs'
import { homedir } from 'os'
import { join } from 'path'

// The dashboard's memory of GitHub: the last-known state of each repo (open PRs, board, completed work) and of the
// views that span every repo (queue, rework status). A read is answered from memory until GitHub says that repo
// changed -- the webhook server's change watch (webhook-server/gh_watch.js) checks every ~20 s with an ETag, and an
// unchanged answer costs nothing -- or the person's own action needs fresh data, or a 30-minute safety refresh.
// Tab switches and timers never reach GitHub on their own (Gil 2026-10-08, #318: the mini's dashboard made ~1,100
// GitHub calls an hour, because any change anywhere cleared every repo's cache). In memory only: one copy per repo.
const SAFETY_MS = 30 * 60_000
// #323: after a failed read, wait before asking GitHub again (1 min, doubling to 15), and never ask while the GitHub gate
// is cooling down. Before this, a refusal left nothing cached, so every screen refresh asked again: 517 refused calls in
// 20 minutes, 0.01 s apart, which went straight back to GitHub the moment the cooldown ended (2026-10-08).
const BACKOFF_MS = 60_000
const MAX_BACKOFF_MS = 15 * 60_000
const GATE_STATE = join(homedir(), '.claude', 'logs', 'gh-gate.json')

// When the GitHub gate (bin/gh) says every caller on this Mac must wait until, in ms; 0 when it doesn't.
export function gateCooldownUntil(file = process.env.MARVIN_GH_GATE_STATE || GATE_STATE) {
  try {
    return (JSON.parse(readFileSync(file, 'utf-8')).cooldown_until || 0) * 1000
  } catch {
    return 0
  }
}

export function createGithubState({ now = Date.now, safetyMs = SAFETY_MS, cooldownUntil = gateCooldownUntil } = {}) {
  const entries = new Map()   // `${kind}|${repo ?? '*'}` -> { value, at, gen, has, pending }
  const failures = new Map()  // same key -> { kind, repo, since, message } while its last read failed (#422)
  const gens = new Map()      // repo -> generation (bumped when GitHub says it changed)
  let allGen = 0              // bumped on any change: what values spanning every repo depend on
  let hits = 0
  let reads = 0
  // Local writes (patch): numbered, and kept per key while a read that left before them is still on its way, so that
  // read's answer gets them re-applied instead of putting the old state back.
  let seq = 0
  const patches = new Map()   // key -> [{ seq, fn }]
  const reading = new Map()   // key -> [seq when each in-flight read left]

  const genOf = (repo) => (repo == null ? allGen : `${allGen}:${gens.get(repo) || 0}`)
  // a per-repo entry depends only on its repo; changedAll() bumps every repo too
  const currentGen = (repo) => (repo == null ? allGen : gens.get(repo) || 0)

  async function startFetch(key, gen, since, fetch, onBackground) {
    try {
      let value = await fetch()
      // Writes made while this read was on its way are newer than its answer: apply them on top.
      for (const p of patches.get(key) || []) if (p.seq > since) value = p.fn(value)
      entries.set(key, { value, at: now(), gen, has: true })
      failures.delete(key)
      if (onBackground) onBackground(value, null)
      return value
    } catch (err) {
      // GitHub refused or is unreachable: show what we last knew, and wait before asking again.
      const cur = entries.get(key) || {}
      const failCount = (cur.failures || 0) + 1
      const retryAt = now() + Math.min(BACKOFF_MS * 2 ** (failCount - 1), MAX_BACKOFF_MS)
      entries.set(key, { ...cur, pending: null, failures: failCount, retryAt, error: err })
      // marvin#422: remember which repos are being answered from an old copy (or not at all), so the screen can say so.
      const [kind, repo] = key.split('|')
      if (!failures.has(key)) failures.set(key, { kind, repo, since: now() })
      failures.get(key).message = String(err?.message || err).split('\n')[0]
      if (onBackground) onBackground(null, err)
      if (cur.has) return cur.value
      throw err
    } finally {
      const left = reading.get(key) || []
      left.splice(left.indexOf(since), 1)
      if (!left.length) { reading.delete(key); patches.delete(key) }
      else patches.set(key, (patches.get(key) || []).filter((p) => p.seq > Math.min(...left)))
    }
  }

  async function get(kind, repo, fetch, { fresh = false, safetyMs: own, minIntervalMs = 0, ignoreGen = false, background = false, onBackground } = {}) {
    const key = `${kind}|${repo ?? '*'}`
    const e = entries.get(key) || { has: false }
    const ttl = own ?? safetyMs
    const gen = currentGen(repo)
    const genCheck = ignoreGen ? true : (e.gen === gen)

    if (!fresh && e.has && genCheck && now() - e.at < ttl) {
      hits += 1
      return e.value
    }
    // #324: a value spanning every repo need not follow every change ping; at most one re-read per interval.
    if (!fresh && e.has && minIntervalMs && now() - e.at < minIntervalMs) {
      hits += 1
      return e.value
    }

    // Background mode: return the remembered value at once and re-read behind it, whether the repo changed or the copy
    // is only past its age limit (marvin#1739: that case made a click wait on GitHub). One re-read at a time.
    // A changed repo is re-read at once, as before; a copy that is only old waits out a backoff or the gate's cooldown
    // (handled below, which also answers from memory).
    const coolingUntil = Math.max(e.retryAt || 0, cooldownUntil())
    if (background && !fresh && e.has && (!genCheck || now() >= coolingUntil)) {
      hits += 1
      if (e.pending) return e.value
      reads += 1
      const since = seq
      if (!reading.has(key)) reading.set(key, [])
      reading.get(key).push(since)
      const pending = new Promise((resolve) => setImmediate(resolve)).then(() => startFetch(key, gen, since, fetch, onBackground))
      entries.set(key, { ...e, pending })
      pending.catch(() => {})
      return e.value
    }

    if (!fresh && e.pending) return e.pending
    // #323: backing off after a failure, or the gate is cooling down: answer from memory, don't ask GitHub.
    const waitUntil = Math.max(e.retryAt || 0, cooldownUntil())
    if (!fresh && now() < waitUntil) {
      hits += 1
      if (e.has) {
        if (background) {
          // Even under backoff, background mode returns the stale value and schedules a later retry
          reads += 1
          const since = seq
          if (!reading.has(key)) reading.set(key, [])
          reading.get(key).push(since)
          setTimeout(() => startFetch(key, gen, since, fetch, onBackground).catch(() => {}), Math.max(0, waitUntil - now()))
        }
        return e.value
      }
      throw e.error || new Error('GitHub is cooling down after a rate limit; trying again shortly')
    }
    reads += 1
    const since = seq
    if (!reading.has(key)) reading.set(key, [])
    reading.get(key).push(since)
    const pending = startFetch(key, gen, since, fetch, background ? onBackground : undefined)
    entries.set(key, { ...e, pending })
    return pending
  }

  // A write the dashboard itself just made (local-first actions): change the remembered value at once, from GitHub's own
  // answer to the write, without a read and without marking the repo changed. A read already on its way gets the same
  // change applied to its answer when it lands. Returns whether a value was remembered. O(1) plus fn.
  function patch(kind, repo, fn) {
    const key = `${kind}|${repo ?? '*'}`
    const e = entries.get(key)
    const next = e?.has ? fn(e.value) : undefined // a throwing fn changes nothing
    seq += 1
    if (reading.has(key)) patches.set(key, [...(patches.get(key) || []), { seq, fn }])
    if (!e?.has) return false
    entries.set(key, { ...e, value: next })
    return true
  }

  function changed(repo) {
    gens.set(repo, (gens.get(repo) || 0) + 1)
    allGen += 1
  }

  function changedAll() {
    for (const r of new Set([...gens.keys(), ...[...entries.keys()].map((k) => k.split('|')[1]).filter((r) => r !== '*')])) {
      gens.set(r, (gens.get(r) || 0) + 1)
    }
    allGen += 1
  }

  // Repos of one kind whose last read failed: [{repo, message, since}] (#422).
  function failing(kind) {
    return [...failures.values()].filter((f) => f.kind === kind).map(({ repo, message, since }) => ({ repo, message, since }))
  }

  // When a value was last read from GitHub (ms), or null: not when it was last served from memory, and a failed re-read
  // keeps the old time (marvin#555, MR Review's "Last checked").
  function fetchedAt(kind, repo) {
    const e = entries.get(`${kind}|${repo ?? '*'}`)
    return e?.has ? e.at : null
  }

  // marvin#1466: what memory holds for one key, without asking GitHub: { value, at } or null.
  function held(kind, repo) {
    const e = entries.get(`${kind}|${repo ?? '*'}`)
    return e?.has ? { value: e.value, at: e.at } : null
  }

  // A value read elsewhere (the Mini's feed), taken as this key's state as of `at`. Clears a failure: the key has a
  // current answer again. Local writes made after this keep applying through patch() as usual.
  function put(kind, repo, value, at = now()) {
    const key = `${kind}|${repo ?? '*'}`
    entries.set(key, { ...(entries.get(key) || {}), value, at, gen: currentGen(repo), has: true, pending: null, failures: 0, retryAt: 0, error: null })
    failures.delete(key)
  }

  // The key is answered from somewhere current (the feed confirmed memory is still newest): no longer failing.
  function clearFailure(kind, repo) {
    failures.delete(`${kind}|${repo ?? '*'}`)
  }

  // Every repo's last-known value of one kind, without asking GitHub: [{repo, value}] (the check watch's input).
  function peek(kind) {
    const out = []
    for (const [key, e] of entries) {
      const bar = key.indexOf('|')
      if (key.slice(0, bar) === kind && e.has) out.push({ repo: key.slice(bar + 1), value: e.value })
    }
    return out
  }

  return { get, patch, localSeq: () => seq, changed, changedAll, failing, fetchedAt, peek, held, put, clearFailure, stats: () => ({ hits, reads, entries: entries.size }), _genOf: genOf }
}

// "github:owner/repo" (the change watch's ping source) -> "owner/repo"
export function repoOfSource(source) {
  const m = typeof source === 'string' ? source.match(/^github:([\w.-]+\/[\w.-]+)$/) : null
  return m ? m[1] : null
}
