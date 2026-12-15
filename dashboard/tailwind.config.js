/** @type {import('tailwindcss').Config} */
import fs from 'fs'
import path from 'path'

// Theme colours are intentionally dashboard-wide (scope Decision C: PR #1594).
// Generated from config/palette/marvin.json (marvin#1489).
let palette = {}
try {
  const paletteFile = path.resolve(path.dirname(import.meta.url.replace('file://', '')), '../config/palette/marvin.json')
  palette = JSON.parse(fs.readFileSync(paletteFile, 'utf8'))
} catch (e) {
  // Dev environment: palette file may not exist yet. Tailwind will work with empty palette,
  // falling back to defaults. The file is required in production builds.
  if (process.env.NODE_ENV === 'production') {
    throw new Error(`Failed to load palette from config/palette/marvin.json: ${e.message}`)
  }
}

const tailwindColors = palette.colours ? {
  'bg-marvin': palette.colours.background,
  'accent-marvin': palette.colours.accent,
  'ok-marvin': palette.colours.ok,
  'error-marvin': palette.colours.error,
  'orange-marvin': palette.colours.orange,
  'moon-marvin': palette.colours.moon,
  'dim-marvin': palette.colours['dim-label'],
  'number-marvin': palette.colours.number,
} : {}

const tailwindRadius = palette.radius ? {
  'DEFAULT': palette.radius.md || '0px',
  'none': palette.radius.none,
  'sm': palette.radius.sm,
  'md': palette.radius.md,
  'lg': palette.radius.lg,
  'xl': palette.radius.xl,
  '2xl': palette.radius['2xl'],
  '3xl': palette.radius['3xl'],
  'full': '9999px',
} : {}

const tailwindFonts = palette.type ? {
  'mono': palette.type.mono ? [palette.type.mono, 'ui-monospace', 'monospace'] : ['ui-monospace', 'monospace'],
  'display': palette.type.display ? [palette.type.display, 'sans-serif'] : ['sans-serif'],
} : {}

export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: tailwindColors,
      borderRadius: tailwindRadius,
      fontFamily: tailwindFonts,
    }
  },
  plugins: []
}
