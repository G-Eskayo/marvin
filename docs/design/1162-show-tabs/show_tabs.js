// Tab management for marvin#1162 show-tabs mock-up. Pure functions, no DOM, no Electron, no persistence.
// Every tab operation (open/close/focus/move/overflow) is extracted here so the "how we'll try to break it" list
// (dashboard/test/show_tabs_proto.test.js) can test the logic even though this PR ships no real feature.
//
// A classic script, not a module, so the page opens inside MARVIN's sandboxed mock-up window with no build. It sets
// globalThis.ShowTabs.
(function (root) {
  'use strict'

  // Validate tab input: must have an id and label at minimum.
  const isValidTab = (tab) => tab && typeof tab === 'object' && tab.id && typeof tab.id === 'string'
  const isValidId = (id) => id && typeof id === 'string'

  // Truncate long labels to a reasonable display length without throwing.
  const truncateLabel = (label) => {
    const str = String(label || '')
    return str.length > 150 ? `${str.slice(0, 147)}…` : str
  }

  // Find a tab by id; return index or -1.
  const findTabIndex = (tabs, id) => {
    if (!isValidId(id)) return -1
    return (tabs || []).findIndex((t) => t && t.id === id)
  }

  // Open a tab: add it if new, focus it if existing. Returns { tabs, activeId }.
  function openTab(currentTabs, tabSpec, activeId) {
    const tabs = [...(currentTabs || [])]
    if (!isValidTab(tabSpec)) return { tabs, activeId }

    const idx = findTabIndex(tabs, tabSpec.id)
    if (idx >= 0) {
      // Reopen: focus the existing tab (even if it's in an error state; don't fork a second one).
      return { tabs, activeId: tabSpec.id }
    }

    // New tab: append and focus.
    const newTab = {
      ...tabSpec,
      id: tabSpec.id,
      kind: tabSpec.kind || 'file',
      state: tabSpec.state || 'ready',
      label: truncateLabel(tabSpec.label)
    }
    tabs.push(newTab)
    return { tabs, activeId: tabSpec.id }
  }

  // A tab's item finished loading (or failed): update that tab in place. A resolution for a tab that is no longer open
  // (closed while it was loading) changes nothing: only openTab, a deliberate open, can bring a closed item back.
  function resolveTab(currentTabs, id, patch, activeId) {
    const tabs = [...(currentTabs || [])]
    const idx = findTabIndex(tabs, id)
    if (idx < 0) return { tabs, activeId }
    const { id: _ignored, ...rest } = patch || {}
    tabs[idx] = { ...tabs[idx], ...rest, ...(rest.label !== undefined ? { label: truncateLabel(rest.label) } : {}) }
    return { tabs, activeId }
  }

  // Close a tab by id. If it was active, focus the previous tab (or null if none remain).
  function closeTab(currentTabs, id, activeId) {
    const tabs = [...(currentTabs || [])]
    if (!isValidId(id)) return { tabs, activeId }

    const idx = findTabIndex(tabs, id)
    if (idx < 0) return { tabs, activeId } // id not found, no-op

    tabs.splice(idx, 1)

    // If the closed tab was active, move focus to the previous tab.
    if (id === activeId) {
      if (idx > 0) {
        return { tabs, activeId: tabs[idx - 1].id }
      } else if (tabs.length > 0) {
        return { tabs, activeId: tabs[0].id }
      } else {
        return { tabs, activeId: null }
      }
    }

    return { tabs, activeId }
  }

  // Focus a tab by id (move it to active without changing order).
  function focusTab(currentTabs, id, activeId) {
    const tabs = currentTabs || []
    if (!isValidId(id)) return { tabs, activeId } // no-op: id invalid, preserve current activeId

    const idx = findTabIndex(tabs, id)
    if (idx < 0) return { tabs, activeId } // no-op: id not found, preserve current activeId

    return { tabs, activeId: id }
  }

  // Move focus left or right in the tab list. Stop at either end (no wrap).
  function moveFocus(currentTabs, activeId, direction) {
    const tabs = currentTabs || []
    if (tabs.length === 0) return { tabs, activeId: null }

    const idx = findTabIndex(tabs, activeId)
    if (idx < 0) return { tabs, activeId: tabs[0].id } // lost focus, go to first

    if (direction === 'left') {
      return { tabs, activeId: idx > 0 ? tabs[idx - 1].id : activeId }
    } else if (direction === 'right') {
      return { tabs, activeId: idx < tabs.length - 1 ? tabs[idx + 1].id : activeId }
    }

    return { tabs, activeId }
  }

  // Split tabs into visible and overflow groups based on mode and width.
  // Returns { visible, overflow }.
  function visibleTabs(currentTabs, mode, containerWidth) {
    const tabs = currentTabs || []
    if (tabs.length === 0) return { visible: [], overflow: [] }

    // Rough tab width estimate: label length + padding + controls.
    const tabWidth = (tab) => {
      const labelWidth = Math.min(truncateLabel(tab.label).length * 7, 200)
      return labelWidth + 50 // controls + padding
    }

    if (mode === 'shrink') {
      // All tabs fit but shrink to fit available space.
      // Every tab stays on the strip: widths scale down together, and the floor drops below 28px only when even that
      // would overflow (20 tabs at 390px become narrow stubs, which is this option's honest cost).
      const totalWidth = tabs.reduce((sum, t) => sum + tabWidth(t), 0)
      const scale = Math.min(1, containerWidth / (totalWidth || 1))
      const floor = Math.min(28, containerWidth / tabs.length)
      const widths = tabs.map((t) => Math.max(floor, tabWidth(t) * scale))
      const sum = widths.reduce((a, b) => a + b, 0)
      const fit = sum > containerWidth ? containerWidth / sum : 1
      return {
        visible: tabs.map((t, i) => ({ ...t, minWidth: Math.floor(widths[i] * fit) })),
        overflow: []
      }
    }

    if (mode === 'menu') {
      // Tabs fit until width cap, then overflow into a menu.
      const widthCap = Math.max(containerWidth * 0.8, 200)
      let used = 0
      const visible = []
      const overflow = []

      // The strip keeps the tabs' order: once one spills into the menu, every tab after it does too.
      for (const t of tabs) {
        const w = tabWidth(t)
        if (overflow.length === 0 && used + w < widthCap) {
          visible.push(t)
          used += w
        } else {
          overflow.push(t)
        }
      }
      // Even a first tab wider than the cap stays visible (truncated) so the strip is never empty; it then leaves the
      // menu, which would otherwise list it twice and count one too many.
      if (visible.length === 0) return { visible: [tabs[0]], overflow: overflow.slice(1) }
      return { visible, overflow }
    }

    // mode === 'scroll' (default): all tabs visible (scrollable container), all stay in visible array.
    return { visible: tabs, overflow: [] }
  }

  root.ShowTabs = {
    openTab,
    resolveTab,
    closeTab,
    focusTab,
    moveFocus,
    visibleTabs
  }
})(typeof globalThis !== 'undefined' ? globalThis : window)
