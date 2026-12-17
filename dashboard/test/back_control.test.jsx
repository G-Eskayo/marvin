import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { BackButton } from '../src/components/BackControl.jsx'

describe('BackButton', () => {
  it('renders with custom label', () => {
    const handleBack = vi.fn()
    const html = renderToStaticMarkup(<BackButton onBack={handleBack} label="Back to board" />)

    expect(html).toContain('← Back to board')
    expect(html).toContain('text-neutral-400')
  })

  it('defaults to "Back" label', () => {
    const handleBack = vi.fn()
    const html = renderToStaticMarkup(<BackButton onBack={handleBack} />)

    expect(html).toContain('← Back')
  })

  it('renders correct styling classes', () => {
    const handleBack = vi.fn()
    const html = renderToStaticMarkup(<BackButton onBack={handleBack} />)

    expect(html).toContain('text-neutral-400')
    expect(html).toContain('hover:text-neutral-200')
  })
})
