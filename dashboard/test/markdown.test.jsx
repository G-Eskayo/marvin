import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import Markdown from '../src/components/Markdown.jsx'

describe('Markdown: urlTransform with trustFileLinks', () => {
  it('passes dash:// links through unchanged', () => {
    const html = renderToStaticMarkup(<Markdown content="[ticket](dash://ticket/G-Eskayo/marvin/1)" />)
    expect(html).toContain('href="#"')
  })

  it('allows file:// links only when trustFileLinks is true', () => {
    const link = '[open](file:///path/to/file.txt)'
    const untrusted = renderToStaticMarkup(<Markdown content={link} />)
    expect(untrusted).toContain('<span>open</span>')

    const trusted = renderToStaticMarkup(<Markdown content={link} trustFileLinks={true} />)
    expect(trusted).toContain('Open on this Mac')
  })

  it('applies safeUrl to external links, keeping safe ones and dropping unsafe ones', () => {
    const web = renderToStaticMarkup(<Markdown content="[site](https://example.com)" />)
    expect(web).toContain('href="https://example.com"')
    expect(web).toContain('target="_blank"')

    const bad = renderToStaticMarkup(<Markdown content="[x](javascript:alert(1))" />)
    expect(bad).not.toContain('javascript:')
    expect(bad).toContain('<span>x</span>')
  })

  it('renders a link with href="" (stripped by safeUrl) as plain text', () => {
    // Create a real link that gets stripped by safeUrl (vbscript: is not allowed)
    const html = renderToStaticMarkup(<Markdown content="[x](vbscript:foo)" />)
    // Should render as plain text with no <a> tag
    expect(html).not.toContain('<a')
    expect(html).toContain('<span>x</span>')
  })
})
