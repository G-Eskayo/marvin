import marvinPalette from '../../../config/palette/marvin.json'

export function applyTheme() {
  if (!marvinPalette || !marvinPalette.colors) return
  const root = document.documentElement
  for (const [key, value] of Object.entries(marvinPalette.colors)) {
    root.style.setProperty(`--marvin-${key}`, value)
  }
}


