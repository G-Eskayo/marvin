import { describe, it, expect, beforeEach, vi } from 'vitest'
import { stateMark, chatLabel, macStatusMessage, visibleRows } from '../src/lib/chat_marks.js'

// marvin#1065: test the helper functions that drive the SessionsPanel component.
// The component itself uses hooks and async rendering, so we test the pure logic here.

const chat = (over = {}) => ({
  id: 'a'.repeat(16),
  mac: 'macbook-pro',
  pane: 16,
  ticket: 1065,
  repo: 'G-Eskayo/marvin',
  cwd: '/wt/x',
  state: 'working',
  waitingFor: null,
  canFocus: true,
  ...over
})

const mac = (id = 'this-mac', chats = [], over = {}) => ({
  id,
  here: id === 'this-mac',
  status: 'ok',
  chats,
  ...over
})

describe('chat_marks (marvin#1065 helpers)', () => {
  describe('stateMark', () => {
    it('marks working state', () => {
      const mark = stateMark('working')
      expect(mark.glyph).toBe('▸')
      expect(mark.word).toBe('Working')
      expect(mark.hex).toBe('#6b9ff7')
    })

    it('marks your-turn state', () => {
      const mark = stateMark('your-turn')
      expect(mark.glyph).toBe('▪')
      expect(mark.word).toBe('Your turn')
    })

    it('marks waiting state', () => {
      const mark = stateMark('waiting')
      expect(mark.word).toBe('Waiting on you')
    })

    it('distinguishes waiting for input from other waiting', () => {
      const waiting = stateMark('waiting', null)
      const waitingInput = stateMark('waiting', 'question')
      expect(waiting.word).toBe('Waiting on you')
      expect(waitingInput.word).toBe('Waiting for input')
    })

    it('marks unknown state', () => {
      const mark = stateMark('unknown')
      expect(mark.word).toBe('Not responding')
    })

    it('marks done state', () => {
      const mark = stateMark('done')
      expect(mark.glyph).toBe('✓')
      expect(mark.word).toBe('Done')
    })
  })

  describe('chatLabel', () => {
    it('shows ticket number if present', () => {
      expect(chatLabel(chat({ ticket: 1065 }))).toBe('#1065')
    })

    it('shows repo name if no ticket', () => {
      expect(chatLabel(chat({ ticket: null, repo: 'G-Eskayo/clarity-captions' }))).toBe('G-Eskayo/clarity-captions')
    })

    it('shows working directory as fallback', () => {
      expect(chatLabel(chat({ ticket: null, repo: null, cwd: '/home/user/work' }))).toBe('/home/user/work')
    })

    it('shows unknown when no identifying info', () => {
      expect(chatLabel(chat({ ticket: null, repo: null, cwd: null }))).toBe('(unknown)')
    })

    it('handles null chat gracefully', () => {
      expect(chatLabel(null)).toBe('')
    })
  })

  describe('macStatusMessage', () => {
    it('reports wezterm-down state', () => {
      expect(macStatusMessage({ status: 'wezterm-down' })).toBe('WezTerm is not running')
    })

    it('reports unreachable state', () => {
      expect(macStatusMessage({ status: 'unreachable' })).toBe('Mac not reachable on the network')
    })

    it('reports when no chats are open', () => {
      expect(macStatusMessage({ status: 'ok', chats: [] })).toBe('No chats open')
    })

    it('reports when ok with chats open', () => {
      expect(macStatusMessage({ status: 'ok', chats: [chat()] })).toBe('')
    })

    it('reports error state with sanitized message', () => {
      const msg = macStatusMessage({ status: 'error', error: 'Python <script>alert(1)</script>' })
      expect(msg).toContain('Error:')
      expect(msg).not.toContain('<script>')
    })

    it('truncates error messages', () => {
      const msg = macStatusMessage({ status: 'error', error: 'x'.repeat(200) })
      expect(msg.length).toBeLessThan(120)
    })
  })

  describe('visibleRows', () => {
    it('shows all rows when under limit', () => {
      const { shown, total, truncated } = visibleRows(10)
      expect(shown).toBe(10)
      expect(total).toBe(10)
      expect(truncated).toBe(false)
    })

    it('caps at 15 rows', () => {
      const { shown, total, truncated } = visibleRows(20)
      expect(shown).toBe(15)
      expect(total).toBe(20)
      expect(truncated).toBe(true)
    })

    it('exactly 15 is not truncated', () => {
      const { shown, truncated } = visibleRows(15)
      expect(shown).toBe(15)
      expect(truncated).toBe(false)
    })

    it('16 is truncated', () => {
      const { shown, truncated } = visibleRows(16)
      expect(shown).toBe(15)
      expect(truncated).toBe(true)
    })
  })
})
