import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { SessionsPanelView } from '../src/components/SessionsPanel.jsx'

const chat = (over = {}) => ({
  id: 'a'.repeat(16),
  mac: 'macbook-pro',
  pane: 16,
  ticket: 1064,
  repo: 'G-Eskayo/marvin',
  state: 'working',
  title: 'chat list',
  canFocus: true,
  ...over
})

describe('SessionsPanelView (presentational)', () => {
  it('renders a list of active chats with state marks', () => {
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [chat()] }] }} now={Date.now()} onFocus={() => {}} />
    )
    expect(html).toContain('sessions-panel')
    expect(html).toContain('#1064')
    expect(html).toContain('chat list')
  })

  it('sorts by state: working first, then waiting, then others', () => {
    const c1 = chat({ state: 'done', title: 'chat one' })
    const c2 = chat({ state: 'working', title: 'chat two' })
    const c3 = chat({ state: 'waiting', title: 'chat three' })
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [c1, c2, c3] }] }} now={Date.now()} onFocus={() => {}} />
    )
    // Chat two (working) should appear before chat three (waiting) and chat one (done)
    expect(html.indexOf('chat two')).toBeLessThan(html.indexOf('chat three'))
    expect(html.indexOf('chat three')).toBeLessThan(html.indexOf('chat one'))
  })

  it('shows a "Show all" button when there are more than 10 chats', () => {
    const many = Array.from({ length: 15 }, (_, i) => chat({ id: `${i}`.repeat(16), title: `chat ${i}` }))
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: many }] }} now={Date.now()} onFocus={() => {}} />
    )
    expect(html).toContain('Show all 15')
  })

  it('renders nothing when there are no chats', () => {
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [] }] }} now={Date.now()} onFocus={() => {}} />
    )
    expect(html).not.toContain('sessions-panel')
  })

  it('renders only Focus button when canFocus is true', () => {
    const c1 = chat({ canFocus: true })
    const c2 = chat({ id: 'b'.repeat(16), canFocus: false })
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [c1, c2] }] }} now={Date.now()} onFocus={() => {}} />
    )
    const focusCount = (html.match(/Focus/g) || []).length
    expect(focusCount).toBe(1)
  })

  it('displays ticket number or repo/cwd when no ticket', () => {
    const c1 = chat({ ticket: null, repo: 'G-Eskayo/engine', cwd: '/w' })
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [c1] }] }} now={Date.now()} onFocus={() => {}} />
    )
    expect(html).toContain('G-Eskayo/engine')
  })

  it('handles null macs gracefully', () => {
    const html = renderToStaticMarkup(
      <SessionsPanelView data={null} now={Date.now()} onFocus={() => {}} />
    )
    expect(html).toBe('')
  })

  it('renders intro text with sufficient contrast (neutral-400, not neutral-500)', () => {
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [chat()] }] }} now={Date.now()} onFocus={() => {}} />
    )
    // The intro text should use neutral-400 for 4.5:1 contrast, not neutral-500
    expect(html).toContain('text-neutral-400')
    expect(html).not.toMatch(/text-neutral-500.*Active chats/)
  })

  it('renders state word alongside glyph (not glyph alone)', () => {
    const html = renderToStaticMarkup(
      <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [chat({ state: 'working' })] }] }} now={Date.now()} onFocus={() => {}} />
    )
    // The glyph should have a title attribute for accessibility
    expect(html).toContain('title="working"')
    // The word "working" should be rendered as text
    expect(html).toContain('>working<')
  })

  it('renders all state words correctly', () => {
    const states = ['working', 'waiting', 'your-turn', 'done', 'unknown']
    for (const state of states) {
      const html = renderToStaticMarkup(
        <SessionsPanelView data={{ macs: [{ id: 'this-mac', here: true, chats: [chat({ state })] }] }} now={Date.now()} onFocus={() => {}} />
      )
      expect(html).toContain(state)
    }
  })
})
