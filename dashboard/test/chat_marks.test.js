import { describe, it, expect } from 'vitest'
import { STATE_MARKS, stateMark, chatLabel, macStatusMessage, visibleRows } from '../src/lib/chat_marks.js'

describe('chat_marks (marvin#1065)', () => {
  describe('stateMark', () => {
    it('returns the correct glyph and word for each state', () => {
      expect(stateMark('working')).toEqual(expect.objectContaining({ glyph: '▸', word: 'Working' }))
      expect(stateMark('waiting')).toEqual(expect.objectContaining({ glyph: '◆', word: 'Waiting on you' }))
      expect(stateMark('your-turn')).toEqual(expect.objectContaining({ glyph: '▪', word: 'Your turn' }))
      expect(stateMark('done')).toEqual(expect.objectContaining({ glyph: '✓', word: 'Done' }))
      expect(stateMark('unknown')).toEqual(expect.objectContaining({ glyph: '?', word: 'Not responding' }))
    })

    it('modifies the waiting word when waitingFor is question', () => {
      const mark = stateMark('waiting', 'question')
      expect(mark.word).toBe('Waiting for input')
      expect(mark.glyph).toBe('◆')
    })

    it('falls back to unknown for unrecognized states', () => {
      const mark = stateMark('something-weird')
      expect(mark).toEqual(STATE_MARKS.unknown)
    })
  })

  describe('chatLabel', () => {
    it('shows ticket number when present', () => {
      expect(chatLabel({ ticket: 1065, repo: 'x', cwd: 'y' })).toBe('#1065')
    })

    it('falls back to repo when no ticket', () => {
      expect(chatLabel({ repo: 'G-Eskayo/marvin', cwd: 'y' })).toBe('G-Eskayo/marvin')
    })

    it('falls back to cwd when no ticket or repo', () => {
      expect(chatLabel({ cwd: '/Users/x/marvin' })).toBe('/Users/x/marvin')
    })

    it('returns empty string for null or undefined', () => {
      expect(chatLabel(null)).toBe('')
      expect(chatLabel(undefined)).toBe('')
    })

    it('shows (unknown) as last resort', () => {
      expect(chatLabel({})).toBe('(unknown)')
    })
  })

  describe('macStatusMessage', () => {
    it('reports wezterm-down', () => {
      expect(macStatusMessage({ status: 'wezterm-down' })).toBe('WezTerm is not running')
    })

    it('reports unreachable', () => {
      expect(macStatusMessage({ status: 'unreachable' })).toBe('Mac not reachable on the network')
    })

    it('reports error with truncated and escaped message', () => {
      const msg = macStatusMessage({ status: 'error', error: '<script>alert("xss")</script>' })
      expect(msg).toContain('Error:')
      expect(msg).not.toContain('<script>')
      expect(msg).toContain('&lt;')
    })

    it('reports no chats for ok status with empty list', () => {
      expect(macStatusMessage({ status: 'ok', chats: [] })).toBe('No chats open')
      expect(macStatusMessage({ status: 'ok', chats: null })).toBe('No chats open')
    })

    it('returns empty string for ok status with chats', () => {
      expect(macStatusMessage({ status: 'ok', chats: [{ pane: 1 }] })).toBe('')
    })
  })

  describe('visibleRows', () => {
    it('shows exact count when below limit', () => {
      const { shown, total, truncated } = visibleRows(5)
      expect(shown).toBe(5)
      expect(total).toBe(5)
      expect(truncated).toBe(false)
    })

    it('shows SHOWN_ROWS when at or above limit', () => {
      const result = visibleRows(20)
      expect(result.shown).toBe(15)
      expect(result.total).toBe(20)
      expect(result.truncated).toBe(true)
    })

    it('never silently drops rows; shows all when exactly at the limit', () => {
      const { shown, truncated } = visibleRows(15)
      expect(shown).toBe(15)
      expect(truncated).toBe(false)
    })
  })
})
