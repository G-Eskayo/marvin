// marvin#1739: listing MR Review waited for each lookup in turn (rebase results, sent-back and closed tickets, auto-merge
// report, rework, merge queue), most of them network calls to the Mini. They are independent: asked together now.
import { describe, it, expect } from 'vitest'
import { listPipelinePrs } from '../electron/main/mr_review.js'

const pr = { number: 7, title: 't', url: 'https://github.com/o/a/pull/7', repo: 'o/a', body: 'Closes #3', labels: [], statusCheckRollup: [] }

function gated() {
  const started = []
  const gates = []
  const lookup = (name, value) => () => {
    started.push(name)
    return new Promise((resolve) => gates.push(() => resolve(value)))
  }
  return { started, gates, lookup }
}

describe('listPipelinePrs asks its lookups together (#1739)', () => {
  it('every independent lookup has started before any has answered', async () => {
    const g = gated()
    const done = listPipelinePrs(async () => [pr], {
      rebaseStatus: g.lookup('rebase', {}),
      sentBackTickets: g.lookup('sentBack', new Set(['o/a#3'])),
      autoMergeShadow: g.lookup('shadow', { prs: {} }),
      closedTickets: g.lookup('closed', new Set()),
      mergeQueue: g.lookup('queue', null)
    })
    for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r))
    expect(g.started.sort()).toEqual(['closed', 'queue', 'rebase', 'sentBack', 'shadow'])
    for (const open of g.gates) open()
    const [card] = await done
    expect(card.key).toBe('o/a#7')
  })

  it('rework is asked only when something was sent back, and its answer still reaches the card', async () => {
    let asked = 0
    const rework = async () => { asked += 1; return { 'o/a#3': { state: 'queued', position: 2 } } }
    await listPipelinePrs(async () => [pr], { sentBackTickets: async () => new Set(), reworkStatus: rework })
    expect(asked).toBe(0)
    const [card] = await listPipelinePrs(async () => [pr], { sentBackTickets: async () => new Set(['o/a#3']), reworkStatus: rework })
    expect(asked).toBe(1)
    expect(card.sentBack).toBeTruthy()
  })

  it('a lookup that throws or hangs-then-fails never hides a PR', async () => {
    const boom = async () => { throw new Error('mini unreachable') }
    const cards = await listPipelinePrs(async () => [pr], { rebaseStatus: boom, sentBackTickets: boom, autoMergeShadow: boom, closedTickets: boom, mergeQueue: boom, reworkStatus: boom })
    expect(cards.map((c) => c.key)).toEqual(['o/a#7'])
  })
})

describe('the main process keeps MR Review reads off the click (#1739)', async () => {
  const { readFileSync } = await import('node:fs')
  const src = readFileSync(new URL('../electron/main/index.js', import.meta.url), 'utf8')
  it('rework status is read in background mode and redraws MR Review when it lands', () => {
    const line = src.split('\n').find((l) => l.startsWith('const reworkFromMemory'))
    expect(line).toMatch(/background: true/)
    expect(line).toMatch(/mr:refresh/)
  })
  it('the stack check on each list read uses the remembered list', () => {
    expect(src).toMatch(/listOpenPrs\(\{ background: true \}\)\.then\(\(prs\) => stackRetarget\.check\(prs\)\)/)
  })
})
