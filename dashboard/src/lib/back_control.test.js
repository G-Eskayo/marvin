import { describe, it, expect, beforeEach } from 'vitest'
import { isBackEvent, shouldTriggerBack } from './back_control.js'

describe('back_control', () => {
  describe('isBackEvent', () => {
    it('returns true for Escape key', () => {
      const e = { key: 'Escape', defaultPrevented: false, isComposing: false }
      expect(isBackEvent(e)).toBe(true)
    })

    it('returns false for Backspace key (not a back trigger)', () => {
      const e = { key: 'Backspace', defaultPrevented: false, isComposing: false }
      expect(isBackEvent(e)).toBe(false)
    })

    it('returns false for other keys', () => {
      const e = { key: 'Enter', defaultPrevented: false, isComposing: false }
      expect(isBackEvent(e)).toBe(false)
    })

    it('returns false if defaultPrevented is true', () => {
      const e = { key: 'Escape', defaultPrevented: true, isComposing: false }
      expect(isBackEvent(e)).toBe(false)
    })

    it('returns false if isComposing is true (IME input)', () => {
      const e = { key: 'Escape', defaultPrevented: false, isComposing: true }
      expect(isBackEvent(e)).toBe(false)
    })

    it('returns false if event is null or has no key', () => {
      expect(isBackEvent(null)).toBe(false)
      expect(isBackEvent(undefined)).toBe(false)
      expect(isBackEvent({})).toBe(false)
    })
  })

  describe('shouldTriggerBack', () => {
    it('returns true for Escape when modal is not open and target is not editable', () => {
      const target = { tagName: 'DIV' }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(true)
    })

    it('returns false when modal is open', () => {
      const target = { tagName: 'DIV' }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: true })).toBe(false)
    })

    it('returns false when target is an INPUT (Backspace would delete text)', () => {
      const target = { tagName: 'INPUT' }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })

    it('returns false when target is a TEXTAREA (Backspace would delete text)', () => {
      const target = { tagName: 'TEXTAREA' }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })

    it('returns false when target is contentEditable', () => {
      const target = { tagName: 'DIV', contentEditable: 'true' }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })

    it('returns false when target has isContentEditable property', () => {
      const target = { tagName: 'DIV', isContentEditable: true }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })

    it('returns false for Backspace (should never be a back trigger)', () => {
      const target = { tagName: 'DIV' }
      const e = { key: 'Backspace', target, defaultPrevented: false, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })

    it('returns false if event has defaultPrevented', () => {
      const target = { tagName: 'DIV' }
      const e = { key: 'Escape', target, defaultPrevented: true, isComposing: false }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })

    it('returns false if event is composing (IME)', () => {
      const target = { tagName: 'DIV' }
      const e = { key: 'Escape', target, defaultPrevented: false, isComposing: true }
      expect(shouldTriggerBack(e, { modalOpen: false })).toBe(false)
    })
  })
})
