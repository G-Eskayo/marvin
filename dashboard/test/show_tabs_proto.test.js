import { describe, it, expect } from 'vitest'
// Tab management mock-up for marvin#1162. These try to break the rules behind open/close/focus/overflow/keyboard.
// A classic script, not a module, so the page opens inside MARVIN's sandboxed mock-up window with no build. It sets
// globalThis.ShowTabs.
import '../../docs/design/1162-show-tabs/show_tabs.js'

const S = globalThis.ShowTabs

const tab = (id, extra = {}) => ({ id, label: `file-${id}.txt`, kind: 'file', state: 'ready', ...extra })
const tabs = (...ids) => ids.map((id) => (typeof id === 'string' ? tab(id) : id))

describe('openTab: single tabs and no duplicates', () => {
  it('opens a tab, returning the new list with activeId set', () => {
    const result = S.openTab([], { id: 'file-a', label: 'file-a.txt', kind: 'file' }, null)
    expect(result.tabs).toHaveLength(1)
    expect(result.tabs[0].id).toBe('file-a')
    expect(result.activeId).toBe('file-a')
  })

  it('appends multiple tabs in call order, keeping all reachable', () => {
    let result = { tabs: [], activeId: null }
    for (let i = 1; i <= 20; i++) {
      result = S.openTab(result.tabs, tab(`file-${i}`), result.activeId)
      expect(result.activeId).toBe(`file-${i}`)
    }
    expect(result.tabs).toHaveLength(20)
    expect(result.tabs.map((t) => t.id)).toEqual(Array.from({ length: 20 }, (_, i) => `file-${i + 1}`))
  })

  it('focuses the existing tab if the same id is opened twice', () => {
    let result = { tabs: tabs('a', 'b', 'c'), activeId: 'a' }
    result = S.openTab(result.tabs, { id: 'b', label: 'file-b.txt', kind: 'file' }, result.activeId)
    expect(result.tabs).toHaveLength(3)
    expect(result.activeId).toBe('b')
  })

  it('focuses an existing error-state tab on reopen, does not fork a second one', () => {
    const list = tabs('a', tab('b', { state: 'error' }), 'c')
    const result = S.openTab(list, { id: 'b', label: 'file-b.txt', kind: 'file' }, 'a')
    expect(result.tabs).toHaveLength(3)
    expect(result.activeId).toBe('b')
  })
})

describe('openTab: racing resolves', () => {
  it('lands two tabs racing with different identities as distinct tabs in call order', () => {
    let result = { tabs: [], activeId: null }
    result = S.openTab(result.tabs, { id: 'chat-1', label: 'chat-1', kind: 'chat', project: 'x' }, result.activeId)
    result = S.openTab(result.tabs, { id: 'chat-2', label: 'chat-2', kind: 'chat', project: 'x' }, result.activeId)
    expect(result.tabs).toHaveLength(2)
    expect(result.tabs[0].id).toBe('chat-1')
    expect(result.tabs[1].id).toBe('chat-2')
  })
})

describe('closeTab: deletion and focus', () => {
  it('removes a tab and shifts focus to the previous tab', () => {
    let result = { tabs: tabs('a', 'b', 'c'), activeId: 'b' }
    result = S.closeTab(result.tabs, 'b', result.activeId)
    expect(result.tabs).toHaveLength(2)
    expect(result.tabs.map((t) => t.id)).toEqual(['a', 'c'])
    expect(result.activeId).toBe('a')
  })

  it('closes a pending tab cleanly without resurrecting it on late resolve', () => {
    let result = { tabs: tabs('a', tab('b', { state: 'pending' }), 'c'), activeId: 'b' }
    result = S.closeTab(result.tabs, 'b', result.activeId)
    expect(result.tabs.map((t) => t.id)).toEqual(['a', 'c'])
    expect(result.activeId).toBe('a')
    // Simulate late resolve: opening the same id should create a new tab, not resurrect the closed one
    result = S.openTab(result.tabs, { id: 'b', label: 'file-b.txt', kind: 'file' }, result.activeId)
    expect(result.tabs.map((t) => t.id)).toEqual(['a', 'c', 'b'])
  })

  it('no-ops with an id that does not exist', () => {
    const list = tabs('a', 'b')
    const result = S.closeTab(list, 'z', 'a')
    expect(result.tabs).toEqual(list)
    expect(result.activeId).toBe('a') // activeId must be preserved
  })
})

describe('focusTab: selection', () => {
  it('focuses an existing tab', () => {
    const list = tabs('a', 'b', 'c')
    const result = S.focusTab(list, 'b', 'a')
    expect(result.activeId).toBe('b')
    expect(result.tabs).toEqual(list) // order unchanged
  })

  it('no-ops when the tab id does not exist, preserving activeId', () => {
    const list = tabs('a', 'b')
    const result = S.focusTab(list, 'z', 'a')
    expect(result.tabs).toEqual(list)
    expect(result.activeId).toBe('a') // activeId must not change
  })

  it('no-ops when focusing the already-active tab', () => {
    const list = tabs('a', 'b', 'c')
    const result = S.focusTab(list, 'b', 'b')
    const result2 = S.focusTab(result.tabs, 'b', 'b')
    expect(result2.tabs).toEqual(result.tabs)
    expect(result2.activeId).toBe('b')
  })
})

describe('moveFocus: keyboard navigation', () => {
  it('moves focus left and right', () => {
    let result = { tabs: tabs('a', 'b', 'c'), activeId: 'b' }
    result = S.moveFocus(result.tabs, result.activeId, 'left')
    expect(result.activeId).toBe('a')
    result = S.moveFocus(result.tabs, result.activeId, 'right')
    expect(result.activeId).toBe('b')
  })

  it('stops at either end without wrapping', () => {
    let result = { tabs: tabs('a', 'b', 'c'), activeId: 'a' }
    result = S.moveFocus(result.tabs, result.activeId, 'left')
    expect(result.activeId).toBe('a') // already at start
    result = { tabs: tabs('a', 'b', 'c'), activeId: 'c' }
    result = S.moveFocus(result.tabs, result.activeId, 'right')
    expect(result.activeId).toBe('c') // already at end
  })

  it('no-ops on an empty tab list', () => {
    const result = S.moveFocus([], 'a', 'left')
    expect(result.activeId).toBeNull()
  })
})

describe('visibleTabs: overflow handling', () => {
  it('scroll mode returns all tabs visible in a scrollable container', () => {
    const list = tabs('a', 'b', 'c', 'd', 'e')
    // Scroll mode: all tabs are visible (in a scrollable container)
    const result = S.visibleTabs(list, 'scroll', 400)
    expect(result.visible.length).toBe(list.length)
    expect(result.overflow.length).toBe(0)
  })

  it('menu mode splits tabs into visible and overflow groups at a narrow width', () => {
    const list = tabs('a', 'b', 'c', 'd', 'e')
    // At a narrow width, only some tabs fit; the rest go into a menu
    const result = S.visibleTabs(list, 'menu', 400)
    expect(result.visible.length).toBeGreaterThan(0)
    expect(result.visible.length).toBeLessThan(list.length)
    expect(result.overflow.length).toBeGreaterThan(0)
    expect(result.visible.length + result.overflow.length).toBe(list.length)
  })

  it('handles shrink mode: all tabs present but truncated', () => {
    const list = tabs('a', 'b', 'c', 'd', 'e')
    const result = S.visibleTabs(list, 'shrink', 300)
    expect(result.visible).toHaveLength(5)
    expect(result.overflow).toHaveLength(0)
  })

  it('handles menu mode: visible fit, overflow into a menu', () => {
    const list = tabs('a', 'b', 'c', 'd', 'e')
    const result = S.visibleTabs(list, 'menu', 400)
    expect(result.visible.length + result.overflow.length).toBe(5)
  })
})

describe('long filenames and misuse', () => {
  it('truncates a very long label to storable length without throwing', () => {
    const longLabel = 'a'.repeat(300)
    const result = S.openTab([], { id: 'long', label: longLabel, kind: 'file' }, null)
    expect(result.tabs[0].label).toBeDefined()
    expect(typeof result.tabs[0].label).toBe('string')
    expect(result.tabs[0].label.length).toBeLessThanOrEqual(150)
    expect(result.tabs[0].label).toContain('…') // must be truncated with ellipsis
  })

  it('no-ops on null or empty input to openTab, preserving activeId', () => {
    const result1 = S.openTab([], null, 'current-id')
    expect(result1.tabs).toHaveLength(0)
    expect(result1.activeId).toBe('current-id') // activeId must not change
    const result2 = S.openTab([], {}, 'other-id')
    expect(result2.tabs).toHaveLength(0)
    expect(result2.activeId).toBe('other-id')
  })

  it('no-ops closeTab and focusTab on undefined/null ids, preserving activeId', () => {
    const list = tabs('a', 'b')
    expect(S.closeTab(list, null, 'a').tabs).toEqual(list)
    expect(S.closeTab(list, null, 'a').activeId).toBe('a')
    expect(S.closeTab(list, undefined, 'a').tabs).toEqual(list)
    expect(S.closeTab(list, undefined, 'a').activeId).toBe('a')
    expect(S.focusTab(list, null, 'a').tabs).toEqual(list)
    expect(S.focusTab(list, null, 'a').activeId).toBe('a')
    expect(S.focusTab(list, undefined, 'a').tabs).toEqual(list)
    expect(S.focusTab(list, undefined, 'a').activeId).toBe('a')
  })
})

describe('persistence and state', () => {
  it('has no internal store: functions are pure with no globalThis pollution', () => {
    // show_tabs.js exports only functions, no state objects. Verify no persistence.
    const exportedKeys = Object.keys(S)
    expect(exportedKeys).toEqual(['openTab', 'closeTab', 'focusTab', 'moveFocus', 'visibleTabs'])
    // All exports must be functions
    exportedKeys.forEach(key => {
      expect(typeof S[key]).toBe('function')
    })
    // No globalThis state added by the module
    expect(globalThis.tabState).toBeUndefined()
    expect(globalThis.tabHistory).toBeUndefined()
  })

  it('late resolve does not resurrect closed tabs (opening recreates as new tab)', () => {
    // Initial state: 3 tabs, file-b is active and pending
    let result = { tabs: tabs('a', tab('b', { state: 'pending' }), 'c'), activeId: 'b' }

    // Close the pending tab while loading
    result = S.closeTab(result.tabs, 'b', result.activeId)
    expect(result.tabs.map((t) => t.id)).toEqual(['a', 'c'])

    // Later, the same id opens (simulating late resolve) — it creates a new tab, not resurrecting
    result = S.openTab(result.tabs, { id: 'b', label: 'file-b.txt', kind: 'file' }, result.activeId)
    expect(result.tabs.map((t) => t.id)).toEqual(['a', 'c', 'b'])
    expect(result.tabs[2].state).toBe('ready') // new tab, not the old pending one
  })
})
