import { describe, it, expect } from 'vitest'
import { backAction, backActionPointer } from '../src/lib/back_action.js'

// Mock keyboard event objects (no DOM dependency)
const mockKeyEvent = (key, options = {}) => ({
  key,
  metaKey: options.metaKey ?? false,
  ctrlKey: options.ctrlKey ?? false,
  altKey: options.altKey ?? false,
  shiftKey: options.shiftKey ?? false
})

// Mock pointer event objects (no DOM dependency)
const mockPointerEvent = (button) => ({ button })

describe('backAction', () => {
  it('returns "back" on Escape when outside a dialog and not editing', () => {
    const event = mockKeyEvent('Escape')
    expect(backAction(event, { hasDialog: false, isEditable: false })).toBe('back')
  })

  it('returns null on Escape when in a dialog', () => {
    const event = mockKeyEvent('Escape')
    expect(backAction(event, { hasDialog: true, isEditable: false })).toBe(null)
  })

  it('returns null on Escape when editing', () => {
    const event = mockKeyEvent('Escape')
    expect(backAction(event, { hasDialog: false, isEditable: true })).toBe(null)
  })

  it('returns "back" on Cmd+[ without other modifiers', () => {
    const event = mockKeyEvent('[', { metaKey: true })
    expect(backAction(event, { hasDialog: false, isEditable: false })).toBe('back')
  })

  it('returns null on Cmd+[ with Ctrl held', () => {
    const event = mockKeyEvent('[', { metaKey: true, ctrlKey: true })
    expect(backAction(event, { hasDialog: false, isEditable: false })).toBe(null)
  })

  it('returns null on Cmd+[ with Alt held', () => {
    const event = mockKeyEvent('[', { metaKey: true, altKey: true })
    expect(backAction(event, { hasDialog: false, isEditable: false })).toBe(null)
  })

  it('returns null on Cmd+[ with Shift held', () => {
    const event = mockKeyEvent('[', { metaKey: true, shiftKey: true })
    expect(backAction(event, { hasDialog: false, isEditable: false })).toBe(null)
  })

  it('returns null on Cmd+[ when editing (protects in-progress edits)', () => {
    const event = mockKeyEvent('[', { metaKey: true })
    expect(backAction(event, { hasDialog: false, isEditable: true })).toBe(null)
  })

  it('returns null for other keys', () => {
    expect(backAction(mockKeyEvent('Enter'), {})).toBe(null)
    expect(backAction(mockKeyEvent('ArrowLeft'), {})).toBe(null)
  })

  it('returns null for null event', () => {
    expect(backAction(null)).toBe(null)
  })

  it('defaults options to hasDialog=false, isEditable=false', () => {
    const event = mockKeyEvent('Escape')
    expect(backAction(event)).toBe('back')
  })
})

describe('backActionPointer', () => {
  it('returns "back" for button === 3 (browser back button)', () => {
    const event = mockPointerEvent(3)
    expect(backActionPointer(event)).toBe('back')
  })

  it('returns null for other buttons', () => {
    expect(backActionPointer(mockPointerEvent(0))).toBe(null) // left click
    expect(backActionPointer(mockPointerEvent(1))).toBe(null) // middle click
    expect(backActionPointer(mockPointerEvent(2))).toBe(null) // right click
  })

  it('returns null for null event', () => {
    expect(backActionPointer(null)).toBe(null)
  })
})
