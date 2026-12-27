import { describe, it, expect, beforeEach } from 'vitest'
import { markModalOpen, markModalClosed, isModalOpen } from './modal_guard.js'

describe('modal_guard', () => {
  beforeEach(() => {
    // Reset the modal state before each test by closing all modals
    markModalClosed('image-viewer')
    markModalClosed('dialog')
    markModalClosed('popover')
    markModalClosed('default')
  })

  it('tracks single modal open state', () => {
    expect(isModalOpen()).toBe(false)
    markModalOpen('image-viewer')
    expect(isModalOpen()).toBe(true)
    markModalClosed('image-viewer')
    expect(isModalOpen()).toBe(false)
  })

  it('handles nested modals with separate names', () => {
    expect(isModalOpen()).toBe(false)
    markModalOpen('image-viewer')
    expect(isModalOpen()).toBe(true)
    markModalOpen('dialog')
    expect(isModalOpen()).toBe(true)
    // Closing first modal should not affect the second
    markModalClosed('image-viewer')
    expect(isModalOpen()).toBe(true)
    // Closing second modal should finally close all
    markModalClosed('dialog')
    expect(isModalOpen()).toBe(false)
  })

  it('handles multiple modals and closing in any order', () => {
    markModalOpen('image-viewer')
    markModalOpen('popover')
    markModalOpen('dialog')
    expect(isModalOpen()).toBe(true)
    // Close in reverse order
    markModalClosed('dialog')
    expect(isModalOpen()).toBe(true)
    markModalClosed('popover')
    expect(isModalOpen()).toBe(true)
    markModalClosed('image-viewer')
    expect(isModalOpen()).toBe(false)
  })

  it('handles duplicate open/close of same modal', () => {
    markModalOpen('dialog')
    markModalOpen('dialog')
    expect(isModalOpen()).toBe(true)
    markModalClosed('dialog')
    expect(isModalOpen()).toBe(false)
  })

  it('defaults modalName to "default" if not provided', () => {
    expect(isModalOpen()).toBe(false)
    markModalOpen()
    expect(isModalOpen()).toBe(true)
    markModalClosed()
    expect(isModalOpen()).toBe(false)
  })
})
