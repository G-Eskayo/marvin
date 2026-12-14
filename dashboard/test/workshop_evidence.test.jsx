import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { buildNow } from '../src/lib/next_step.js'
import { WorkshopNow } from '../src/components/WorkshopTab.jsx'
import { SAMPLE_NOW, SAMPLE_REPO, sampleFeed, sampleSource, memoryStore, patched } from '../scripts/workshop_sample.mjs'

// marvin#1729: the screenshot script's sample feed must keep showing every part of the Now view, or the PR
// screenshots it makes stop showing what a change did. Made-up data only: never the owner's repos.
describe('workshop evidence sample', () => {
  const render = (extra) => renderToStaticMarkup(<WorkshopNow feed={sampleFeed(buildNow, extra)} onOpen={() => {}} now={SAMPLE_NOW} store={memoryStore()} />)

  it('fills every section of the Now view', () => {
    const html = render()
    for (const id of ['now-stuck', 'now-yours', 'now-marvin', 'now-next', 'now-waiting']) expect(html, id).toContain(`data-testid="${id}"`)
  })

  it('a scenario can make the list stale', () => {
    expect(render({ failed: ['GitHub'] })).toContain('data-testid="as-of"')
  })

  it('is made-up data in a made-up repo', () => {
    const src = sampleSource()
    for (const x of [...src.prs, ...src.tickets, ...src.running, ...src.queue]) expect(x.repo).toBe(SAMPLE_REPO)
    expect(SAMPLE_REPO).toBe('example/app')
  })

  it('the memory store never touches the real one', () => {
    const s = memoryStore({ a: '1' })
    s.setItem('b', 2)
    expect([s.getItem('a'), s.getItem('b'), s.getItem('c')]).toEqual(['1', '2', null])
  })

  it('a scenario patches sample items by number, and refuses a number the sample lacks', () => {
    const src = patched(sampleSource(), { prs: { 150: { title: 'Patched' } } })
    expect(src.prs.find((p) => p.number === 150).title).toBe('Patched')
    expect(sampleSource().prs.find((p) => p.number === 150).title).not.toBe('Patched')
    expect(() => patched(sampleSource(), { tickets: { 999: {} } })).toThrow(/no tickets #999/)
  })
})
