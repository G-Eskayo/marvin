// "How are my projects going", "what's each chat doing", "what's waiting on me" (marvin#1869), answered by MARVIN
// itself from files on this machine, read at the moment of asking: no model, no network. At most three sentences,
// work named by its title, never by a number.
//
//   chats:     ~/.claude/logs/sessions-active.json (each chat tab's state, lib/session_work.py) and the talk-mode file
//              ~/.local/share/marvin-satellite/talk.json (what each chat on the Dot is called and is about)
//   held:      ~/.local/share/marvin-satellite/held.json (what Gil said for a busy chat, waiting to be passed on)
//   merging:   ~/.claude/logs/merge-queue.json and merge-inflight.json (the webhook server's merge queue and the merges
//              running now), titles from ~/.claude/logs/github-feed.json
//
// A file that's missing or half-written is said to be unreadable; nothing is ever guessed from it. "Merging" is only
// said when merge-inflight.json lists the change, fresh, at that moment.
import { readFileSync } from 'fs'
import { createHash } from 'crypto'
import os from 'os'
import path from 'path'
import { normalise } from './voice_instant.js'

const INFLIGHT_STALE_MS = 3 * 3600 * 1000   // lib/webhook_restart.py MERGE_INFLIGHT_STALE_SECONDS: older is a leftover
const CHAT_RECENT_MS = 24 * 3600 * 1000     // a chat tab not heard from in a day isn't counted
const NAMED = 3                              // names said in one list; the rest are "and two more"
const WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve']

const ALL = /^(?:hows|how is|how are) (?:my|the|our) (?:projects?|work|things) (?:going|doing|coming along)(?: today| right now| so far)?$|^(?:project|projects|work) (?:status|update)$|^(?:give me )?(?:a |the )?(?:status update|status of my projects)$/
const CHATS = /^(?:whats|what is|what are) (?:each|every|all) (?:of )?(?:my |the )?(?:chats?|tabs?) (?:doing|working on|up to)$|^(?:what are|whats) (?:my|the) (?:chats|tabs) (?:doing|working on|up to)$/
const WAITING = /^(?:whats|what is|what are|is anything|is there anything) (?:waiting (?:on|for) me|needs? me|needing me)$|^what needs me(?: now)?$|^whats waiting$/

export function asWords(n) {
  return WORDS[n] ?? 'many'
}

function readJson(file) {
  try {
    return { ok: true, value: JSON.parse(readFileSync(file, 'utf-8')) }
  } catch (err) {
    return { ok: false, missing: err?.code === 'ENOENT' }
  }
}

const isObj = (v) => v && typeof v === 'object' && !Array.isArray(v)

// A title as it's said: no ticket or PR numbers, no "Area:" prefix, its first clause, a few words.
export function sayTitle(title) {
  let t = String(title || '').replace(/\(?\b(?:ticket|issue|pr|pull request)s?\s*#?\d+\)?/gi, ' ').replace(/#\d+/g, ' ')
  t = t.replace(/^[^:]{1,30}:\s*/, '').split(/[,;(]| - /)[0]
  t = t.replace(/[`*_|<>[\]{}]/g, ' ').replace(/\d+(?:\.\d+)*/g, ' ').replace(/\s+/g, ' ').trim()
  const words = t.split(' ').filter(Boolean)
  return words.length ? words.slice(0, 10).join(' ') : ''
}

function list(names, verbOne, verbMany) {
  const shown = names.slice(0, NAMED)
  const more = names.length - shown.length
  const all = more > 0 ? [...shown, `${asWords(more)} more`] : shown
  const joined = all.length > 1 ? `${all.slice(0, -1).join(', ')} and ${all.at(-1)}` : all[0]
  return `${joined} ${all.length > 1 ? verbMany : verbOne}`
}

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1)

export function createProjectsSkill({ home = os.homedir(), now = Date.now, mac = null } = {}) {
  const logs = path.join(home, '.claude', 'logs')
  const satellite = path.join(home, '.local', 'share', 'marvin-satellite')
  const idOf = (key) => createHash('sha256').update(key).digest('hex').slice(0, 16)

  function chatsNow() {
    const sessions = readJson(path.join(logs, 'sessions-active.json'))
    if (!sessions.ok && sessions.missing) return []      // no chat has ever started here
    if (!sessions.ok || !isObj(sessions.value)) return null
    const talk = readJson(path.join(satellite, 'talk.json'))
    const named = talk.ok && isObj(talk.value) && isObj(talk.value.chats) ? talk.value.chats : {}
    const out = []
    for (const [key, rec] of Object.entries(isObj(sessions.value.chats) ? sessions.value.chats : {})) {
      if (!isObj(rec) || (mac && rec.mac !== mac) || rec.state === 'done') continue
      const at = Number(rec.state_at ?? rec.seen_at) * 1000
      if (Number.isFinite(at) && now() - at > CHAT_RECENT_MS) continue
      const mine = isObj(named[idOf(key)]) ? named[idOf(key)] : {}
      const branch = String(rec.branch || '').split('/').pop().replace(/^\d+-?/, '').replace(/[-_]+/g, ' ').trim()
      const name = String(mine.name || '').trim() || (branch && !/^(main|master|head)$/i.test(branch) ? branch : '')
      out.push({ id: idOf(key), name, about: String(mine.about || ''), state: rec.state, waitingFor: rec.waiting_for })
    }
    let unnamed = 0
    for (const c of out) if (!c.name) c.name = unnamed++ ? 'another unnamed chat' : 'an unnamed chat'
    return out
  }

  function titles() {
    const f = readJson(path.join(logs, 'github-feed.json'))
    const byUrl = new Map()
    for (const [repo, entry] of Object.entries(f.ok && isObj(f.value?.repos) ? f.value.repos : {})) {
      const prs = Array.isArray(entry?.prs?.value) ? entry.prs.value : []
      for (const p of prs) if (isObj(p) && Number.isInteger(p.number)) byUrl.set(`https://github.com/${repo}/pull/${p.number}`, p.title)
    }
    return (url) => sayTitle(byUrl.get(url)) || 'one of your changes'
  }

  function mergesNow() {
    const q = readJson(path.join(logs, 'merge-queue.json'))
    if (!q.ok) return { queue: q.missing ? 'missing' : 'broken' }
    if (!isObj(q.value) || !isObj(q.value.repos)) return { queue: 'broken' }
    const items = []
    for (const r of Object.values(q.value.repos)) {
      for (const i of Array.isArray(r?.items) ? r.items : []) if (isObj(i) && typeof i.url === 'string') items.push(i)
    }
    const f = readJson(path.join(logs, 'merge-inflight.json'))
    let running = null
    if (f.ok && isObj(f.value)) {
      running = Object.entries(f.value)
        .filter(([url, e]) => url.startsWith('https://github.com/') && isObj(e) && Number.isFinite(e.startedAt) && now() - e.startedAt < INFLIGHT_STALE_MS)
        .map(([url]) => url)
    }
    return { queue: 'ok', items, running }   // running null: can't tell what's merging, so it's never said
  }

  function heldNow() {
    const h = readJson(path.join(satellite, 'held.json'))
    const chats = h.ok && isObj(h.value?.chats) ? h.value.chats : {}
    return Object.values(chats).filter((c) => isObj(c) && Array.isArray(c.lines) && c.lines.length).map((c) => c.name || 'a chat')
  }

  function chatSentence(chats, { about = false } = {}) {
    if (chats === null) return "I couldn't see your chats just now."
    if (!chats.length) return 'No chats are open.'
    if (about) {
      const each = chats.slice(0, NAMED).map((c) => {
        const doing = c.state === 'working' ? 'is working' : c.state === 'waiting' ? 'needs you at the keyboard' : 'is waiting for your next step'
        const on = c.about ? `, on ${c.about.split(/\s+/).slice(0, 8).join(' ').replace(/[.,;:]+$/, '')}` : ''
        return `${c.name} ${doing}${on}`
      })
      const more = chats.length - each.length
      return cap(`${each.join('; ')}${more > 0 ? `; and ${asWords(more)} more` : ''}.`)
    }
    const working = chats.filter((c) => c.state === 'working').map((c) => c.name)
    const needs = chats.filter((c) => c.state === 'waiting').map((c) => c.name)
    const idle = chats.filter((c) => c.state !== 'working' && c.state !== 'waiting').map((c) => c.name)
    const parts = []
    if (working.length) parts.push(list(working, 'is working', 'are working'))
    if (needs.length) parts.push(list(needs, 'needs you at the keyboard', 'need you at the keyboard'))
    if (idle.length) parts.push(list(idle, 'is waiting for your next step', 'are waiting for your next step'))
    return cap(`${parts.join('; ')}.`)
  }

  function mergeSentence(m, title) {
    if (m.queue === 'missing') return "I can't see the merge queue on this machine."
    if (m.queue === 'broken') return "I couldn't read the merge queue just now."
    const running = m.running ? m.items.filter((i) => m.running.includes(i.url)).map((i) => i.url) : []
    const extra = m.running ? m.running.filter((u) => !running.includes(u)) : []
    const merging = [...running, ...extra]
    const waiting = m.items.filter((i) => !merging.includes(i.url))
    const held = waiting.filter((i) => isObj(i.hold)).length
    const queued = waiting.length
      ? `${asWords(waiting.length)} approved ${waiting.length === 1 ? 'change is' : 'changes are'} queued${held ? `, ${held === waiting.length && held > 1 ? 'all' : asWords(held)} of them on hold` : ''}`
      : ''
    if (merging.length) {
      const what = list(merging.map(title), '', '').trim()
      return `Merging now: ${what}${waiting.length ? `, and ${asWords(waiting.length)} more ${waiting.length === 1 ? 'is' : 'are'} queued` : ''}.`
    }
    if (m.running === null) return `${cap(queued || 'the merge queue is empty')}.`
    return queued ? `Nothing is merging; ${queued}.` : 'Nothing is merging, and the merge queue is empty.'
  }

  function waitingSentence(chats, m, held, title, { mentionChats }) {
    const bits = []
    if (mentionChats && chats?.length) {
      const needs = chats.filter((c) => c.state === 'waiting').map((c) => c.name)
      if (needs.length) bits.push(list(needs, 'needs you at the keyboard', 'need you at the keyboard'))
    }
    const onHold = m.queue === 'ok' ? m.items.filter((i) => isObj(i.hold)).map((i) => title(i.url)) : []
    if (onHold.length) bits.push(`on hold: ${list(onHold, '', '').trim()}`)
    if (held.length) bits.push(`I'm holding what you said for ${list(held, '', '').trim()} until ${held.length > 1 ? "they're" : "it's"} free`)
    return bits.length ? cap(`${bits.join('; ')}.`) : ''
  }

  function takes(text) {
    const t = normalise(text)
    return !!t && (ALL.test(t) || CHATS.test(t) || WAITING.test(t))
  }

  async function answer(text) {
    const t = normalise(text)
    if (!t) return null
    const kind = ALL.test(t) ? 'all' : CHATS.test(t) ? 'chats' : WAITING.test(t) ? 'waiting' : null
    if (!kind) return null
    const chats = chatsNow()
    if (kind === 'chats') return { skill: 'projects', speech: chatSentence(chats, { about: true }) }
    const m = mergesNow()
    const title = titles()
    const held = heldNow()
    if (kind === 'waiting') {
      const w = waitingSentence(chats, m, held, title, { mentionChats: true })
      return { skill: 'projects', speech: w || (chats === null ? "I couldn't see your chats just now." : 'Nothing is waiting on you.') }
    }
    const speech = [chatSentence(chats), mergeSentence(m, title), waitingSentence(chats, m, held, title, { mentionChats: false })]
      .filter(Boolean).join(' ')
    return { skill: 'projects', speech }
  }

  return { takes, answer }
}
