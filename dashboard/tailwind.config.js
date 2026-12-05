import { readFileSync } from 'fs'
import { join, resolve } from 'path'
import { fileURLToPath } from 'url'

const dashboardDir = fileURLToPath(new URL('.', import.meta.url))
const repoRoot = resolve(dashboardDir, '..')
const palettePath = resolve(repoRoot, 'config/palette/marvin.json')
const paletteJson = JSON.parse(readFileSync(palettePath, 'utf8'))

// Build a Tailwind colour palette from the semantic tokens
const tailwindColours = {}
const marvinColours = paletteJson.colours || {}
for (const [name, value] of Object.entries(marvinColours)) {
  tailwindColours[`marvin-${name}`] = `var(--marvin-${name})`
}

// Font family from the palette
const fontFamily = paletteJson.type_fallback
  ? [paletteJson.type, ...paletteJson.type_fallback]
  : [paletteJson.type, 'ui-monospace', 'monospace']

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: tailwindColours,
      fontFamily: {
        mono: fontFamily
      },
      borderRadius: {
        DEFAULT: '0'
      }
    }
  },
  plugins: []
}
