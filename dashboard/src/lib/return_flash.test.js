import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { nextReturnFlash, takePendingFlash, applyReturnFlash, flashElement, resetFlashState } from './return_flash.js'

describe('nextReturnFlash and takePendingFlash', () => {
  beforeEach(() => {
    resetFlashState()
  })

  it('stores a key with nextReturnFlash', () => {
    nextReturnFlash('check:1')
    // takePendingFlash should be able to take it
    const ref = { current: { querySelector: () => null } }
    const key = takePendingFlash(ref)
    expect(key).toBe('check:1')
  })

  it('returns null when no pending key', () => {
    const ref = { current: { querySelector: () => null } }
    const key = takePendingFlash(ref)
    expect(key).toBeNull()
  })

  it('consumes key once only', () => {
    nextReturnFlash('check:1')
    const ref = { current: { querySelector: () => null } }

    const key1 = takePendingFlash(ref)
    expect(key1).toBe('check:1')

    // Second call should return null (already consumed)
    const key2 = takePendingFlash(ref)
    expect(key2).toBeNull()
  })

  it('does not consume if containerRef is not ready', () => {
    nextReturnFlash('check:1')
    const ref = { current: null }

    const key = takePendingFlash(ref)
    expect(key).toBeNull()

    // Key is still pending, can be taken when ref is ready
    ref.current = { querySelector: () => null }
    const key2 = takePendingFlash(ref)
    expect(key2).toBe('check:1')
  })

  it('allows multiple hooks to consume different keys', () => {
    nextReturnFlash('check:1')

    const ref1 = { current: { querySelector: () => null } }
    const key1 = takePendingFlash(ref1)
    expect(key1).toBe('check:1')

    // Different key set
    nextReturnFlash('check:2')
    const ref2 = { current: { querySelector: () => null } }
    const key2 = takePendingFlash(ref2)
    expect(key2).toBe('check:2')
  })

  it('allows same key to flash multiple times after re-opening', () => {
    // First drill-down: open and flash check:1
    nextReturnFlash('check:1')
    const ref = { current: { querySelector: () => null } }
    const key1 = takePendingFlash(ref)
    expect(key1).toBe('check:1')

    // User closes the drilldown and re-opens the same check
    // (without calling resetFlashState, as production code doesn't)
    nextReturnFlash('check:1')
    const key2 = takePendingFlash(ref)
    expect(key2).toBe('check:1', 'same key should flash again after re-opening')
  })

  it('resets consumed set when flash state is reset', () => {
    nextReturnFlash('check:1')
    const ref = { current: { querySelector: () => null } }
    takePendingFlash(ref)

    resetFlashState()

    // After reset, pending is cleared and consumed is cleared
    nextReturnFlash('check:1')
    const key = takePendingFlash(ref)
    expect(key).toBe('check:1')
  })
})

describe('applyReturnFlash', () => {
  let container, target

  beforeEach(() => {
    vi.useFakeTimers()
    container = {
      querySelector: vi.fn()
    }
    target = {
      classList: {
        add: vi.fn(),
        remove: vi.fn(),
        contains: vi.fn((name) => target._classes?.has(name) ?? false)
      },
      _classes: new Set(),
      scrollIntoView: vi.fn(),
      _flashTimeout: null
    }
    target.classList.add.mockImplementation((name) => target._classes.add(name))
    target.classList.remove.mockImplementation((name) => target._classes.delete(name))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('finds and flashes a return anchor by key', () => {
    container.querySelector.mockReturnValue(target)
    applyReturnFlash('check:1', container)
    expect(container.querySelector).toHaveBeenCalledWith('[data-return-anchor="check:1"]')
    expect(target.classList.add).toHaveBeenCalledWith('return-flash-highlight')
  })

  it('scrolls target into view', () => {
    container.querySelector.mockReturnValue(target)
    applyReturnFlash('check:1', container)
    expect(target.scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' })
  })

  it('removes highlight after delay', () => {
    container.querySelector.mockReturnValue(target)
    applyReturnFlash('check:1', container)
    expect(target.classList.add).toHaveBeenCalledWith('return-flash-highlight')

    vi.advanceTimersByTime(2000)
    expect(target.classList.remove).toHaveBeenCalledWith('return-flash-highlight')
  })

  it('handles missing anchor gracefully', () => {
    container.querySelector.mockReturnValue(null)
    expect(() => applyReturnFlash('missing:key', container)).not.toThrow()
  })

  it('handles null container gracefully', () => {
    expect(() => applyReturnFlash('key', null)).not.toThrow()
  })
})

describe('flashElement', () => {
  let element

  beforeEach(() => {
    vi.useFakeTimers()
    element = {
      classList: {
        add: vi.fn(),
        remove: vi.fn(),
        contains: vi.fn((name) => element._classes?.has(name) ?? false)
      },
      _classes: new Set(),
      scrollIntoView: vi.fn(),
      _flashTimeout: null
    }
    element.classList.add.mockImplementation((name) => element._classes.add(name))
    element.classList.remove.mockImplementation((name) => element._classes.delete(name))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('adds and removes highlight class', () => {
    flashElement(element)
    expect(element.classList.add).toHaveBeenCalledWith('return-flash-highlight')

    vi.advanceTimersByTime(2000)
    expect(element.classList.remove).toHaveBeenCalledWith('return-flash-highlight')
  })

  it('scrolls element into view', () => {
    flashElement(element)
    expect(element.scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' })
  })

  it('handles multiple rapid flashes', () => {
    flashElement(element)
    vi.advanceTimersByTime(500)
    flashElement(element)
    expect(element.classList.add).toHaveBeenCalledWith('return-flash-highlight')

    vi.advanceTimersByTime(2000)
    expect(element.classList.remove).toHaveBeenCalledWith('return-flash-highlight')
  })

  it('allows custom duration', () => {
    flashElement(element, 500)
    expect(element.classList.add).toHaveBeenCalledWith('return-flash-highlight')

    vi.advanceTimersByTime(400)
    // Should not have removed yet
    expect(element.classList.remove).not.toHaveBeenCalled()

    vi.advanceTimersByTime(100)
    expect(element.classList.remove).toHaveBeenCalledWith('return-flash-highlight')
  })

  it('handles null element gracefully', () => {
    expect(() => flashElement(null)).not.toThrow()
  })
})
