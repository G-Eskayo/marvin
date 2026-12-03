import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import StageViewToggle from '../src/components/StageViewToggle.jsx'

describe('StageViewToggle', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('renders with loading state initially (before API fetch)', () => {
    vi.stubGlobal('window', {
      api: {
        stageView: {
          get: vi.fn().mockResolvedValue(false)
        }
      }
    })
    // Static render shows initial state before effects run
    const html = renderToStaticMarkup(<StageViewToggle />)
    expect(html).toContain('Stage view')
    expect(html).toContain('Loading')
  })

  it('renders a switch button with proper role and aria-checked', () => {
    vi.stubGlobal('window', {
      api: {
        stageView: {
          get: vi.fn().mockResolvedValue(false)
        }
      }
    })
    const html = renderToStaticMarkup(<StageViewToggle />)
    expect(html).toContain('role="switch"')
    expect(html).toContain('aria-checked')
  })

  it('renders with disabled button while loading', () => {
    vi.stubGlobal('window', {
      api: {
        stageView: {
          get: vi.fn().mockResolvedValue(false)
        }
      }
    })
    const html = renderToStaticMarkup(<StageViewToggle />)
    expect(html).toContain('disabled')
  })
})
