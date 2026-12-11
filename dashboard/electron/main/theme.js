/**
 * Shared theme helper for Electron windows (marvin#1489).
 * Reads config/palette/marvin.json's background colour for use as window backgroundColor.
 * Logs and falls back to #000 on any failure (never throws during window creation).
 */
import { readFileSync } from 'fs'
import { resolve } from 'path'
import { fileURLToPath } from 'url'
import { dirname } from 'path'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)

function getThemeBackground() {
  const DEFAULT = '#000'
  try {
    const paletteFile = resolve(__dirname, '../../../config/palette/marvin.json')
    const palette = JSON.parse(readFileSync(paletteFile, 'utf8'))
    if (palette.colours?.background && typeof palette.colours.background === 'string') {
      return palette.colours.background
    }
  } catch (e) {
    console.warn(`theme.js: Failed to read palette background, falling back to ${DEFAULT}:`, e.message)
  }
  return DEFAULT
}

export { getThemeBackground }
