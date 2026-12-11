/**
 * Apply theme colours from config/palette/marvin.json as CSS custom properties.
 * Pure function; called during boot and show-window initialization (Option A scope: already-themed surfaces only).
 * Maps marvin.json colours to the CSS property names that boot.css and show_window.css expect.
 * @param {object} colours - The colours object from marvin.json
 * @returns {object} CSS custom property map ready for use in style attributes or setProperty calls
 */
export function buildThemeProperties(colours) {
  if (!colours || typeof colours !== 'object') return {}
  return {
    '--dash': colours.background || '#000',
    '--bg': colours.background || '#000',
    '--amber': colours.accent || '#f0b32a',
    '--green': colours.ok || '#54ff8a',
    '--red': colours.error || '#ff645a',
    '--orange': colours.orange || '#ff6a1f',
    '--moon': colours.moon || '#cfd6e6',
    '--dim': colours['dim-label'] || '#b89235',
  }
}

/**
 * Apply theme custom properties to a DOM element's inline style.
 * Safe to call multiple times; idempotent for elements that already have the properties.
 * @param {object} colours - The colours object from marvin.json
 * @param {HTMLElement} element - The element to style (defaults to document.documentElement)
 */
export function applyTheme(colours, element = undefined) {
  const target = element || (typeof document !== 'undefined' ? document.documentElement : null)
  if (!target) return
  const props = buildThemeProperties(colours)
  Object.entries(props).forEach(([key, value]) => {
    target.style.setProperty(key, value)
  })
}
