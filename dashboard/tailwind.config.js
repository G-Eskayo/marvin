import fs from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)

// generated from config/palette/marvin.json
const palette = JSON.parse(fs.readFileSync(path.join(__dirname, '../config/palette/marvin.json'), 'utf8'))

const colors = {
  transparent: 'transparent',
  current: 'currentColor',
  ...Object.fromEntries(
    Object.entries(palette.colors || {}).map(([key, value]) => [
      `marvin-${key}`,
      value
    ])
  )
}

const borderRadius = {
  'DEFAULT': '0px',
  'none': '0px',
  'sm': '0px',
  'md': '0px',
  'lg': '0px',
  'xl': '0px',
  '2xl': '0px',
  '3xl': '0px',
  'full': palette.radius?.full || '9999px'
}

const fontFamily = {
  sans: [palette.type?.mono || 'Share Tech Mono', 'ui-monospace', 'monospace'],
  mono: [palette.type?.mono || 'Share Tech Mono', 'ui-monospace', 'monospace'],
  display: [palette.type?.display || 'Saira Condensed', 'Arial Narrow', 'sans-serif']
}

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors,
      borderRadius,
      fontFamily
    }
  },
  plugins: []
}
