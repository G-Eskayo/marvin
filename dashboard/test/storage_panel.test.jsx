import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { StoragePanelView } from '../src/components/StoragePanel.jsx'

// #1611 review: the old tests grepped the source text. These render the panel in each state the plan names.
const base = {
  machine: 'mac-mini-1',
  dispatch_guard: { min_disk_gb: 15, available_gb: 22.4, has_slots: true },
  cold_drive: { connected: true, health: { status: 'ok', message: 'SMART not readable over USB; last scrub clean' } },
  catalog: { total_count: 2, grouped: { build: { marvin: { count: 2, size_raw: 2e9, size_stored: 1e9, items: [{ id: 'b:1' }, { id: 'b:2' }] } } } }
}
const render = (props) => renderToStaticMarkup(<StoragePanelView {...props} />)

describe('StoragePanelView', () => {
  it('loading', () => {
    expect(render({ loading: true })).toContain('Loading storage status')
  })
  it('error from the service', () => {
    const html = render({ status: { error: 'python not found' } })
    expect(html).toContain('python not found')
  })
  it('empty catalog says so', () => {
    const html = render({ status: { ...base, catalog: { total_count: 0, grouped: {} } } })
    expect(html).toContain('No items stored yet')
  })
  it('a catalog error shows under the empty state', () => {
    const html = render({ status: { ...base, catalog: { error: 'catalog unreadable' } } })
    expect(html).toContain('No items stored yet')
    expect(html).toContain('catalog unreadable')
  })
  it('disconnected drive is said in words, not only colour (WCAG: colour never alone)', () => {
    const html = render({ status: { ...base, cold_drive: { connected: false } } })
    expect(html).toContain('Cold drive not connected')
  })
  it('lists items with stored and raw sizes', () => {
    const html = render({ status: base })
    expect(html).toContain('Storage Items (2)')
    expect(html).toContain('marvin')
    expect(html).toContain('1.00 GB / 2.00 GB')
  })
  it('slot state is in words as well as colour', () => {
    expect(render({ status: base })).toContain('Available')
    expect(render({ status: { ...base, dispatch_guard: { ...base.dispatch_guard, has_slots: false } } })).toContain('All in use')
  })
  it('free space shows one decimal; a missing value is left out, never "NaN"', () => {
    expect(render({ status: base })).toContain('22.4 GB')
    const html = render({ status: { ...base, dispatch_guard: { min_disk_gb: 15, has_slots: true } } })
    expect(html).not.toContain('NaN')
    expect(html).not.toContain('Available:')
  })
  it('a catalog mismatch is flagged with the ids', () => {
    const html = render({ status: { ...base, cold_drive: { ...base.cold_drive, catalog_diff: { only_local: ['x:1'], only_drive: [], differ: [] } } } })
    expect(html).toContain('Catalog Mismatch')
    expect(html).toContain('x:1')
  })
})
